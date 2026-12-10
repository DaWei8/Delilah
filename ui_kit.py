"""Delilah design system for the Hub (PyQt6): tokens, stylesheet and components.

Principles
- One page template: title + description, one primary action, the rest in an overflow menu.
- People-facing collections are grouped lists (rows with hover actions), not raw tables.
- Adding things happens in a Composer at the top of the list; it previews what it understood.
- Every action gives feedback (Toast, with Undo where possible); destructive actions confirm.
- Empty states explain what will appear and how to add the first item.
- Readouts (times, counts, sizes, paths) are set in the mono face so they align.
"""
from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QEasingCurve, QPointF, QPropertyAnimation, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QAction, QColor, QFont, QFontMetrics, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PyQt6.QtWidgets import (
    QBoxLayout, QDialog, QFrame, QGraphicsDropShadowEffect, QGraphicsOpacityEffect, QGridLayout, QHBoxLayout, QLabel,
    QLineEdit, QMenu,
    QPushButton, QScrollArea, QSizePolicy, QToolButton, QVBoxLayout, QWidget,
)

# ---------------------------------------------------------------------- tokens
SPACE = {1: 4, 2: 8, 3: 12, 4: 16, 5: 20, 6: 24, 8: 32, 10: 40}
RADIUS = {"sm": 10, "md": 14, "lg": 22}
CONTENT_MAX = 1040          # reading width for list pages
WIDE_MAX = 1320             # master-detail pages
UI_FONT = "Outfit"           # bundled in assets/fonts (OFL); falls back to Inter
MONO_FONT = "JetBrains Mono"
TYPE = {                    # px size, weight, letter-spacing
    "hero": (36, 600, -0.8), "display": (30, 600, -0.6), "title": (18, 600, -0.2), "heading": (15, 600, 0),
    "body": (14, 400, 0), "small": (13, 400, 0), "micro": (12, 600, 0),
}
THEMES: dict[str, dict[str, str]] = {
    "blue": {
        "label": "Blue", "swatch": "#3b82f6",
        "bg": "#090d16", "panel": "#0d1320", "surface": "#121a2b", "raised": "#192338", "hover": "#162033",
        "field": "#0b101b", "line": "#1f2c44", "line2": "#2c3e5e", "scroll_hover": "#3d547d",
        "text": "#eef4ff", "dim": "#9cb0d0", "mute": "#687d9e",
        "accent": "#3b82f6", "accent_hover": "#60a5fa", "accent_ink": "#ffffff",
        "good": "#34d399", "warn": "#f2b84b", "bad": "#f2637e", "alarm": "#ff8a3d", "info": "#38bdf8",
    },
    "green": {
        "label": "Green", "swatch": "#10b981",
        "bg": "#08100d", "panel": "#0c1612", "surface": "#111f19", "raised": "#182b23", "hover": "#15261f",
        "field": "#0a130f", "line": "#1d352b", "line2": "#294a3c", "scroll_hover": "#386653",
        "text": "#ecfdf5", "dim": "#9cc5b3", "mute": "#658d7c",
        "accent": "#10b981", "accent_hover": "#34d399", "accent_ink": "#042619",
        "good": "#34d399", "warn": "#f2b84b", "bad": "#f2637e", "alarm": "#ff8a3d", "info": "#38bdf8",
    },
    "black": {
        "label": "Black", "swatch": "#1e293b",
        "bg": "#000000", "panel": "#050608", "surface": "#0b0d12", "raised": "#131720", "hover": "#10141c",
        "field": "#05070a", "line": "#1b202c", "line2": "#283042", "scroll_hover": "#3b4761",
        "text": "#f8fafc", "dim": "#94a3b8", "mute": "#64748b",
        "accent": "#38bdf8", "accent_hover": "#7dd3fc", "accent_ink": "#041624",
        "good": "#34d399", "warn": "#f2b84b", "bad": "#f2637e", "alarm": "#ff8a3d", "info": "#38bdf8",
    },
    "white": {
        "label": "Light", "swatch": "#e7e4fb",
        "bg": "#f3f2fa", "panel": "#ffffff", "surface": "#ffffff", "raised": "#f4f4fa", "hover": "#f7f6fd",
        "field": "#ffffff", "line": "#e9e9f3", "line2": "#dcdcea", "scroll_hover": "#a3a6bb",
        "text": "#15161b", "dim": "#545768", "mute": "#80849a",
        "accent": "#6d5efc", "accent_hover": "#5a4bf0", "accent_ink": "#ffffff",
        "good": "#10b981", "warn": "#f59e0b", "bad": "#e5487a", "alarm": "#f97316", "info": "#3b82f6",
        # shell: pink-to-blue wash, frosted cards, charcoal primary, cyan-lilac selection
        "ground_a": "#fbe8f1", "ground_b": "#f2f1fb", "ground_c": "#e1eafe",
        "glass": "rgba(255,255,255,0.55)", "glass_line": "rgba(255,255,255,0.95)", "card": "rgba(255,255,255,0.86)",
        "primary": "#232329", "primary_hover": "#3b3b45", "primary_ink": "#ffffff",
        "sel_a": "#c3ebfb", "sel_b": "#e6cffc", "sel_ink": "#15161b",
    },
    "cyan": {
        "label": "Cyan", "swatch": "#06b6d4",
        "bg": "#081014", "panel": "#0c161c", "surface": "#112028", "raised": "#182c37", "hover": "#152730",
        "field": "#0a1419", "line": "#1d3542", "line2": "#2a4b5c", "scroll_hover": "#3a677d",
        "text": "#ecfeff", "dim": "#9cc2ce", "mute": "#648b99",
        "accent": "#06b6d4", "accent_hover": "#22d3ee", "accent_ink": "#042026",
        "good": "#34d399", "warn": "#f2b84b", "bad": "#f2637e", "alarm": "#ff8a3d", "info": "#38bdf8",
    },
    "violet": {
        "label": "Violet", "swatch": "#a397ff",
        "bg": "#0c0b10", "panel": "#100f16", "surface": "#15141c", "raised": "#1c1a25", "hover": "#1a1922",
        "field": "#0f0e14", "line": "#24222e", "line2": "#312f3e", "scroll_hover": "#46435a",
        "text": "#eceaf3", "dim": "#a09db1", "mute": "#6f6c83",
        "accent": "#a397ff", "accent_hover": "#b6adff", "accent_ink": "#120f1f",
        "good": "#3dd68c", "warn": "#f2b84b", "bad": "#f2637e", "alarm": "#ff8a3d", "info": "#5ab8f0",
    },
    "amber": {
        "label": "Amber", "swatch": "#f59e0b",
        "bg": "#0f0d0a", "panel": "#16130e", "surface": "#1e1a13", "raised": "#29231a", "hover": "#241f17",
        "field": "#13100c", "line": "#332b1f", "line2": "#473c2b", "scroll_hover": "#61523b",
        "text": "#fefce8", "dim": "#c2b89b", "mute": "#8c8269",
        "accent": "#f59e0b", "accent_hover": "#fbbf24", "accent_ink": "#1f1300",
        "good": "#34d399", "warn": "#fbbf24", "bad": "#f2637e", "alarm": "#ff8a3d", "info": "#38bdf8",
    },
}
CURRENT_THEME = "blue"
C = dict(THEMES["blue"])
ACCENT = C["accent"]


def rgba(hex_color: str, a: float) -> str:
    c = QColor(hex_color)
    return f"rgba({c.red()},{c.green()},{c.blue()},{a})"


def _mix(a: str, b: str, t: float) -> str:
    ca, cb = QColor(a), QColor(b)
    return QColor(round(ca.red() + (cb.red() - ca.red()) * t), round(ca.green() + (cb.green() - ca.green()) * t),
                  round(ca.blue() + (cb.blue() - ca.blue()) * t)).name()


def _derive_shell_tokens(c: dict):
    """Themes that don't define the shell tokens get them from their own palette."""
    c.setdefault("ground_a", c["bg"])
    c.setdefault("ground_b", c["bg"])
    c.setdefault("ground_c", _mix(c["bg"], c["accent"], 0.10))
    c.setdefault("glass", rgba(c["panel"], 0.72))
    c.setdefault("glass_line", c["line"])
    c.setdefault("card", c["surface"])
    c.setdefault("primary", c["accent"])
    c.setdefault("primary_hover", c["accent_hover"])
    c.setdefault("primary_ink", c["accent_ink"])
    c.setdefault("sel_a", _mix(c["surface"], c["accent"], 0.30))
    c.setdefault("sel_b", _mix(c["surface"], c["accent"], 0.14))
    c.setdefault("sel_ink", c["text"])


def load_fonts():
    """Register the bundled UI font (call once a QApplication exists). Falls back to Inter."""
    global UI_FONT
    from pathlib import Path
    from PyQt6.QtGui import QFontDatabase
    from PyQt6.QtWidgets import QApplication
    if QApplication.instance() is None:
        return
    fams = set()
    for f in sorted((Path(__file__).resolve().parent / "assets" / "fonts").glob("*.ttf")):
        fid = QFontDatabase.addApplicationFont(str(f))
        if fid >= 0:
            fams.update(QFontDatabase.applicationFontFamilies(fid))
    if "Outfit" not in fams and "Outfit" not in QFontDatabase.families():
        UI_FONT = "Inter"


def build_qss() -> str:
    _derive_shell_tokens(C)
    acc = C["accent"]
    sel = f"qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {C['sel_a']}, stop:1 {C['sel_b']})"
    return f"""
* {{ font-family: '{UI_FONT}', 'Inter', 'Cantarell', sans-serif; font-size: 14px; color: {C['text']}; }}
QMainWindow, QDialog {{ background: {C['bg']}; }}
#root {{ background: qlineargradient(x1:0, y1:1, x2:1, y2:0, stop:0 {C['ground_a']}, stop:0.5 {C['ground_b']}, stop:1 {C['ground_c']}); }}
QToolTip {{ background: {C['primary']}; color: {C['primary_ink']}; border: none; padding: 6px 10px; border-radius: 8px; }}

/* shell: floating sidebar card, dark brand pill, pill nav */
#sidewrap, #navcanvas, #topbar {{ background: transparent; }}
QFrame#sidecard {{ background: {C['glass']}; border: 1px solid {C['glass_line']}; border-radius: 26px; }}
QFrame#brandbar {{ background: {C['primary']}; border-radius: 18px; }}
QLabel#brandname {{ color: {C['primary_ink']}; font-size: 19px; font-weight: 600; letter-spacing: -0.3px; background: transparent; }}
QToolButton#brandmenu {{ background: transparent; border: none; border-radius: 12px; min-width: 40px; min-height: 40px; }}
QToolButton#brandmenu:hover {{ background: {rgba(C['primary_ink'], 0.12)}; }}
QPushButton#quicktile {{ background: {C['card']}; border: 1px solid {C['line']}; border-radius: 16px; min-height: 68px; padding: 0; }}
QPushButton#quicktile:hover {{ border-color: {C['line2']}; background: {C['hover']}; }}
QPushButton#quicktile[dashed="true"] {{ border: 1px dashed {C['line2']}; }}
QLabel#quicklabel {{ font-size: 13.5px; font-weight: 500; background: transparent; }}
#navgroup {{ color: {C['mute']}; font-size: 13px; font-weight: 500; padding: 10px 4px 2px 6px; background: transparent; }}
QPushButton#nav {{ background: {C['card']}; border: 1px solid {C['line']}; border-radius: 14px; text-align: left; padding: 0 14px;
    min-height: 46px; color: {C['dim']}; }}
QPushButton#nav:hover {{ background: {C['hover']}; border-color: {C['line2']}; }}
QPushButton#nav:checked {{ background: {sel}; border: 1px solid transparent; }}
#navcount {{ color: {C['mute']}; font-family: '{MONO_FONT}'; font-size: 12px; background: transparent; }}
QPushButton#searchpill {{ background: {C['card']}; border: 1px solid {C['glass_line']}; border-radius: 26px; min-height: 52px;
    text-align: left; padding: 0 6px 0 16px; }}
QPushButton#searchpill:hover {{ border-color: {C['line2']}; }}
QLabel#searchhint {{ color: {C['mute']}; font-size: 14.5px; background: transparent; }}
QPushButton#pillprimary, QPushButton#primary {{ background: {C['primary']}; color: {C['primary_ink']}; border: 1px solid {C['primary']};
    border-radius: 20px; padding: 0 18px; min-height: 40px; font-weight: 500; }}
QPushButton#pillprimary:hover, QPushButton#primary:hover {{ background: {C['primary_hover']}; border-color: {C['primary_hover']}; }}
QLineEdit#command {{ background: {C['card']}; border: 1px solid {C['line']}; border-radius: 22px; padding: 0 16px 0 10px;
    min-height: 44px; font-size: 14px; }}
QLineEdit#command:focus {{ border-color: {acc}; }}

/* selectable option tiles (e.g. notification modes): no outlines, fill shows state */
QFrame#optiontile {{ background: {C['card']}; border: none; border-radius: 16px; }}
QFrame#optiontile[surface="raised"] {{ background: {C['raised']}; }}
QFrame#optiontile:hover {{ background: {C['hover']}; }}
QFrame#optiontile:focus {{ border: 2px solid {C['line2']}; }}
QFrame#optiontile[active="true"] {{ background: {sel}; }}
QFrame#optiontile QLabel {{ background: transparent; border: none; }}
QLabel#optiontitle {{ font-size: 15px; font-weight: 500; }}
QFrame#optiontile[active="true"] QLabel#optiontitle {{ font-weight: 600; color: {C['sel_ink']}; }}
QLabel#optiondesc {{ color: {C['dim']}; font-size: 13px; }}
QFrame#optiontile QLabel#optionradio {{ background: transparent; border: 2px solid {C['line2']}; border-radius: 9px; }}
QFrame#optiontile QLabel#optionradio[active="true"] {{ background: {C['sel_ink']}; border: 5px solid {C['panel']}; }}
QFrame#optiontile QLabel#optionicon {{ background: {C['panel']}; border-radius: 17px; }}
QFrame#optiontile[surface="raised"] QLabel#optionicon {{ background: {C['card']}; }}

/* account / connection card (e.g. Google Calendar on Schedule) */
QFrame#apptile {{ background: {C['card']}; border: none; border-radius: 20px; }}
QFrame#apptile QLabel {{ background: transparent; border: none; }}
QLabel#appicon {{ background: {C['raised']}; border-radius: 22px; }}
QFrame#gcalpill {{ background: {C['card']}; border: 1px solid {C['glass_line']}; border-radius: 22px; }}
QFrame#gcalpill QLabel {{ background: transparent; border: none; }}
QFrame#gcalpill QLabel#gcalicon {{ background: #ffffff; border: 1px solid {C['line']}; border-radius: 14px; }}
QFrame#gcalpill[state="connected"] QLabel#gcalicon {{ border: 2px solid {C['good']}; }}
QToolButton#gcalpick {{ background: transparent; border: none; border-radius: 12px; padding: 4px 8px;
    color: {C['dim']}; font-size: 12.5px; }}
QToolButton#gcalpick:hover {{ background: {C['field']}; color: {C['text']}; }}
QToolButton#gcalpick::menu-indicator {{ image: none; width: 0; }}
QFrame#linkcard {{ background: {C['card']}; border: none; border-radius: 18px; }}
QFrame#linkcard QLabel {{ background: transparent; border: none; }}
QFrame#linkcard QLabel#linkicon {{ background: #ffffff; border: 1px solid {C['line']}; border-radius: 21px; }}

/* overview hero: mode tiles, big composer, action chips */
QToolButton#modetile {{ background: {C['card']}; border: 1px solid {C['glass_line']}; border-radius: 20px; padding: 12px 6px 10px 6px;
    font-size: 14px; font-weight: 500; color: {C['text']}; }}
QToolButton#modetile:hover {{ border-color: {C['line2']}; background: {C['hover']}; }}
QToolButton#modetile[active="true"] {{ background: {sel}; border-color: transparent; }}
QFrame#bigcomposer {{ background: {C['card']}; border: 1px solid {C['glass_line']}; border-radius: 24px; }}
QFrame#bigcomposer[focus="true"] {{ border-color: {acc}; }}
QLineEdit#bigask {{ background: transparent; border: none; padding: 0; min-height: 48px; font-size: 16px; }}
QToolButton#sendbtn {{ background: {C['primary']}; border: none; border-radius: 22px; min-width: 44px; min-height: 44px; }}
QToolButton#sendbtn:hover {{ background: {C['primary_hover']}; }}
QPushButton#chip {{ background: {C['card']}; border: 1px solid {C['line2']}; border-radius: 17px; min-height: 34px; padding: 0 14px;
    font-size: 13px; font-weight: 500; }}
QPushButton#chip:hover {{ background: {C['hover']}; }}
QPushButton#chip[primary="true"] {{ background: {C['primary']}; border-color: {C['primary']}; color: {C['primary_ink']}; }}
QPushButton#chip[primary="true"]:hover {{ background: {C['primary_hover']}; }}

/* type: four sizes (36/30 titles, 18 section, 14 body, 13 small), sentence case, no tracked capitals */
QLabel#hero {{ font-size: 36px; font-weight: 600; letter-spacing: -0.8px; }}
QLabel#display {{ font-size: 30px; font-weight: 600; letter-spacing: -0.6px; }}
QLabel#title {{ font-size: 18px; font-weight: 600; letter-spacing: -0.2px; }}
QLabel#heading {{ font-size: 15px; font-weight: 600; }}
QLabel#body {{ font-size: 14px; }}
QLabel#desc {{ color: {C['dim']}; font-size: 14px; }}
QLabel#small {{ color: {C['dim']}; font-size: 13px; }}
QLabel#faint {{ color: {C['mute']}; font-size: 13px; }}
QLabel#micro {{ color: {C['mute']}; font-size: 12px; font-weight: 600; }}
QLabel#mono {{ font-family: '{MONO_FONT}'; font-size: 13px; color: {C['dim']}; }}
QFrame#clockcard {{ background: {C['card']}; border: 1px solid {C['glass_line']}; border-radius: 26px; }}
QFrame#clocksep {{ background: {C['line2']}; }}
QLabel#clockday {{ color: {acc}; font-size: 10.5px; font-weight: 700; letter-spacing: 1.2px; }}
QLabel#clockdate {{ color: {C['text']}; font-size: 13px; font-weight: 500; }}
QLabel#clocktime {{ color: {C['text']}; font-size: 22px; font-weight: 600; letter-spacing: 0.5px; }}
QLabel#monoStrong {{ font-family: '{MONO_FONT}'; font-size: 14px; color: {C['text']}; }}
QLabel#stat {{ font-family: '{MONO_FONT}'; font-size: 26px; font-weight: 500; letter-spacing: -0.5px; }}
QLabel#kbd, QPushButton#kbd {{ color: {C['mute']}; background: {C['card']}; border: 1px solid {C['line2']}; border-radius: 8px; padding: 2px 8px;
    min-height: 26px; font-family: '{MONO_FONT}'; font-size: 12px; }}
QPushButton#kbd:hover {{ color: {C['text']}; border-color: {acc}; background: {C['hover']}; }}

/* surfaces */
QFrame#panel {{ background: {C['card']}; border: 1px solid {C['glass_line']}; border-radius: 22px; }}
QFrame#tile {{ background: {C['card']}; border: 1px solid {C['glass_line']}; border-radius: 20px; }}
QFrame#divider {{ background: {C['line']}; min-height: 1px; max-height: 1px; border: none; }}
QFrame#row {{ background: {C['card']}; border: 1px solid {C['line']}; border-radius: 16px; }}
QFrame#row:hover {{ background: {C['hover']}; border-color: {C['line2']}; }}
QFrame#row[selected="true"] {{ background: {sel}; border-color: transparent; }}
QFrame#row[tone="alarm"] {{ background: {rgba(C['alarm'], 0.08)}; border: 1px solid {rgba(C['alarm'], 0.35)}; }}
QFrame#composer {{ background: {C['card']}; border: 1px solid {C['glass_line']}; border-radius: 20px; }}
QFrame#composer[focus="true"] {{ border-color: {acc}; }}
QFrame#toast {{ background: {C['primary']}; border: none; border-radius: 14px; }}
QFrame#toast QLabel {{ color: {C['primary_ink']}; }}
QFrame#inspector {{ background: {C['glass']}; border-left: 1px solid {C['glass_line']}; }}

/* controls: 40px buttons, 42px fields, 44px round icon buttons */
QPushButton {{ background: {C['card']}; border: 1px solid {C['line2']}; border-radius: 12px; padding: 0 16px;
    min-height: 40px; font-weight: 500; }}
QPushButton:hover {{ background: {C['hover']}; border-color: {C['line2']}; }}
QPushButton:pressed {{ background: {C['raised']}; }}
QPushButton:focus {{ border-color: {acc}; }}
QPushButton:disabled {{ color: {C['mute']}; }}
QPushButton#ghost {{ background: transparent; border: 1px solid transparent; color: {C['dim']}; }}
QPushButton#ghost:hover {{ background: {C['hover']}; color: {C['text']}; }}
QPushButton#danger {{ background: {C['bad']}; color: #ffffff; border: 1px solid {C['bad']}; border-radius: 20px; font-weight: 600; }}
QPushButton#danger:hover {{ background: {C['bad']}; }}
QPushButton#link {{ background: transparent; border: none; color: {acc}; padding: 0 4px; min-height: 28px; font-weight: 600; }}
QPushButton#link:hover {{ color: {C['accent_hover']}; }}
QPushButton#seg {{ background: transparent; border: none; border-radius: 10px; padding: 0 14px; min-height: 34px; color: {C['dim']}; }}
QPushButton#seg:hover {{ color: {C['text']}; }}
QPushButton#seg:checked {{ background: {C['primary']}; color: {C['primary_ink']}; border: none; }}
QFrame#segbar {{ background: {C['card']}; border: 1px solid {C['line']}; border-radius: 13px; }}
QToolButton#iconbtn {{ background: {C['card']}; border: 1px solid {C['glass_line']}; border-radius: 22px; padding: 0; min-width: 44px; min-height: 44px; }}
QToolButton#iconbtn:hover {{ background: {C['hover']}; border-color: {C['line2']}; }}
QToolButton#iconbtn::menu-indicator {{ image: none; width: 0; }}
QLineEdit, QComboBox, QPlainTextEdit {{ background: {C['field']}; border: 1px solid {C['line2']}; border-radius: 12px;
    padding: 0 12px; min-height: 42px; selection-background-color: {rgba(acc, 0.35)}; }}
QLineEdit#bare {{ background: transparent; border: none; padding: 0; min-height: 44px; font-size: 15px; }}
QPlainTextEdit {{ padding: 10px 12px; }}
QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus {{ border-color: {acc}; }}
QComboBox::drop-down {{ border: none; width: 26px; }}
QAbstractSpinBox {{ background: {C['field']}; border: 1px solid {C['line2']}; border-radius: 12px; padding: 0 10px;
    min-height: 40px; selection-background-color: {rgba(acc, 0.35)}; }}
QAbstractSpinBox:focus {{ border-color: {acc}; }}
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{ width: 0; border: none; }}
QFrame#stepper {{ background: {C['field']}; border: 1px solid {C['line2']}; border-radius: 12px; }}
QFrame#stepper[focus="true"] {{ border-color: {acc}; }}
QFrame#stepper QLineEdit {{ background: transparent; border: none; padding: 0; min-height: 38px; font-weight: 600; }}
QToolButton#stepbtn {{ background: transparent; border: none; border-radius: 9px; }}
QToolButton#stepbtn:hover {{ background: {C['hover']}; }}
QToolButton#stepbtn:pressed {{ background: {rgba(acc, 0.18)}; }}
QToolButton#stepbtn:disabled {{ background: transparent; }}
QPushButton#timefield {{ background: {C['field']}; border: 1px solid {C['line2']}; border-radius: 12px;
    padding: 0 10px 0 10px; min-height: 40px; text-align: left; font-weight: 600; color: {C['text']}; }}
QPushButton#timefield:hover {{ border-color: {acc}; }}
QFrame#timepop {{ background: {C['panel']}; border: 1px solid {C['line2']}; border-radius: 14px; }}
QPushButton#timecell {{ background: transparent; border: 1px solid transparent; border-radius: 8px; min-height: 30px;
    min-width: 38px; padding: 0; color: {C['text']}; }}
QPushButton#timecell:hover {{ background: {C['hover']}; }}
QPushButton#timecell:checked {{ background: {acc}; color: {C['accent_ink']}; font-weight: 600; }}
QComboBox QAbstractItemView, QMenu {{ background: {C['panel']}; border: 1px solid {C['line2']}; border-radius: 12px; padding: 6px; }}
QMenu::item {{ padding: 9px 16px 9px 12px; border-radius: 8px; }}
QMenu::item:selected {{ background: {rgba(acc, 0.14)}; }}
QMenu::separator {{ height: 1px; background: {C['line']}; margin: 4px 6px; }}
QCheckBox {{ color: {C['dim']}; spacing: 8px; }}
QCheckBox::indicator {{ width: 18px; height: 18px; border-radius: 6px; border: 1px solid {C['line2']}; background: {C['field']}; }}
QCheckBox::indicator:checked {{ background: {acc}; border-color: {acc}; }}

/* tables (data-heavy pages only) */
QTableWidget {{ background: {C['card']}; border: 1px solid {C['glass_line']}; border-radius: 16px; gridline-color: transparent;
    selection-background-color: {rgba(acc, 0.12)}; selection-color: {C['text']}; outline: none; }}
QTableWidget::item {{ padding: 0 12px; border-bottom: 1px solid {C['line']}; }}
QHeaderView::section {{ background: transparent; color: {C['mute']}; border: none; border-bottom: 1px solid {C['line2']};
    padding: 10px 12px; font-size: 13px; font-weight: 600; }}

QScrollArea {{ background: transparent; border: none; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {C['line2']}; border-radius: 3px; min-height: 36px; margin: 0 2px; }}
QScrollBar::handle:vertical:hover {{ background: {C['scroll_hover']}; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {C['line2']}; border-radius: 3px; min-width: 36px; margin: 2px 0; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QSplitter::handle {{ background: transparent; }}
"""


def apply_theme(name: str) -> str:
    global ACCENT, QSS, CURRENT_THEME
    key = (name or "blue").strip().lower()
    if key not in THEMES:
        key = "blue"
    CURRENT_THEME = key
    C.clear()
    C.update(THEMES[key])
    _derive_shell_tokens(C)
    ACCENT = C["accent"]
    if "_ICONS" in globals():
        _ICONS.clear()
    QSS = build_qss()
    return QSS


try:
    import config as _cfg
    QSS = apply_theme(getattr(_cfg, "THEME", "blue"))
except Exception:
    QSS = build_qss()


def repolish(w: QWidget):
    w.style().unpolish(w)
    w.style().polish(w)


# ---------------------------------------------------------------------- icons
def _icon_paths(name):
    P = QPainterPath

    def path(*cmds):
        p = P()
        for c in cmds:
            c(p)
        return p
    m = lambda x, y: (lambda p: p.moveTo(x, y))
    l = lambda x, y: (lambda p: p.lineTo(x, y))

    def rr(x, y, w, h, r):
        return lambda p: p.addRoundedRect(QRectF(x, y, w, h), r, r)

    def el(cx, cy, rx, ry=None):
        return lambda p: p.addEllipse(QPointF(cx, cy), rx, ry if ry is not None else rx)

    def arc(x, y, w, h, a0, span):
        return lambda p: (p.arcMoveTo(QRectF(x, y, w, h), a0), p.arcTo(QRectF(x, y, w, h), a0, span))
    return {
        "overview": [path(rr(3.5, 3.5, 7, 7, 1.8), rr(13.5, 3.5, 7, 7, 1.8), rr(3.5, 13.5, 7, 7, 1.8), rr(13.5, 13.5, 7, 7, 1.8))],
        "todo": [path(rr(3.5, 3.5, 17, 17, 4)), path(m(8, 12.2), l(10.8, 15), l(16.2, 9.2))],
        "kb": [path(m(4, 5.5), l(4, 19), l(11, 17.5), l(11, 4), l(4, 5.5)), path(m(20, 5.5), l(20, 19), l(13, 17.5), l(13, 4), l(20, 5.5))],
        "browser": [path(el(12, 12, 8.5)), path(el(12, 12, 3.6, 8.5)), path(m(3.5, 12), l(20.5, 12))],
        "alarms": [path(el(12, 13, 7)), path(m(12, 9.5), l(12, 13), l(14.5, 14.8)), path(m(4.5, 5.5), l(7, 3.5)), path(m(19.5, 5.5), l(17, 3.5))],
        "timer": [path(el(12, 13.5, 7)), path(m(12, 13.5), l(12, 10)), path(m(9.5, 3.5), l(14.5, 3.5)), path(m(12, 3.5), l(12, 6.5))],
        "bell": [path(m(6, 16.5), l(6, 11), (lambda p: p.cubicTo(6, 7.2, 8.6, 5, 12, 5)), (lambda p: p.cubicTo(15.4, 5, 18, 7.2, 18, 11)),
                      l(18, 16.5), l(19.5, 18), l(4.5, 18), l(6, 16.5)), path(m(10, 20.5), l(14, 20.5))],
        "calendar": [path(rr(3.5, 5, 17, 15.5, 3)), path(m(3.5, 10), l(20.5, 10)), path(m(8, 3), l(8, 7)), path(m(16, 3), l(16, 7))],
        "memory": [path(m(12, 3.5), l(14.2, 9.8), l(20.5, 12), l(14.2, 14.2), l(12, 20.5), l(9.8, 14.2), l(3.5, 12), l(9.8, 9.8), l(12, 3.5))],
        "history": [path(arc(3.5, 3.5, 17, 17, 160, -320)), path(m(4.2, 8.2), l(4.6, 11.6), l(8, 11)), path(m(12, 8), l(12, 12.4), l(15, 14))],
        "data": [path(el(12, 6.5, 7.5, 3)), path(m(4.5, 6.5), l(4.5, 17.5)), path(m(19.5, 6.5), l(19.5, 17.5)),
                 path(arc(4.5, 14.5, 15, 6, 180, 180)), path(arc(4.5, 9, 15, 6, 180, 180))],
        "logs": [path(rr(3.5, 4.5, 17, 15, 3)), path(m(7.5, 9.5), l(10, 12), l(7.5, 14.5)), path(m(12.5, 15), l(16.5, 15))],
        "settings": [path(el(12, 12, 3)), path(m(12, 3.5), l(12, 6)), path(m(12, 18), l(12, 20.5)), path(m(3.5, 12), l(6, 12)),
                     path(m(18, 12), l(20.5, 12)), path(m(6, 6), l(7.8, 7.8)), path(m(16.2, 16.2), l(18, 18)),
                     path(m(18, 6), l(16.2, 7.8)), path(m(7.8, 16.2), l(6, 18))],
        "search": [path(el(10.5, 10.5, 6.5)), path(m(15.5, 15.5), l(20.5, 20.5))],
        "plus": [path(m(12, 5), l(12, 19)), path(m(5, 12), l(19, 12))],
        "close": [path(m(6.5, 6.5), l(17.5, 17.5)), path(m(17.5, 6.5), l(6.5, 17.5))],
        "check": [path(m(5.5, 12.5), l(10, 17), l(18.5, 7.5))],
        "trash": [path(m(4.5, 7), l(19.5, 7)), path(m(9.5, 7), l(9.5, 4.5), l(14.5, 4.5), l(14.5, 7)),
                  path(m(6.5, 7), l(7.5, 20), l(16.5, 20), l(17.5, 7)), path(m(10.5, 11), l(10.5, 16)), path(m(13.5, 11), l(13.5, 16))],
        "edit": [path(m(4.5, 19.5), l(5.5, 15.5), l(15.5, 5.5), l(18.5, 8.5), l(8.5, 18.5), l(4.5, 19.5)), path(m(13.5, 7.5), l(16.5, 10.5))],
        "copy": [path(rr(8.5, 8.5, 11, 11, 2.5)), path(m(15.5, 8.5), l(15.5, 6.5), (lambda p: p.quadTo(15.5, 4.5, 13.5, 4.5)),
                                                    l(6.5, 4.5), (lambda p: p.quadTo(4.5, 4.5, 4.5, 6.5)), l(4.5, 13.5),
                                                    (lambda p: p.quadTo(4.5, 15.5, 6.5, 15.5)), l(8.5, 15.5))],
        "more": [path(el(6, 12, 0.9)), path(el(12, 12, 0.9)), path(el(18, 12, 0.9))],
        "refresh": [path(arc(4.5, 4.5, 15, 15, 60, -300)), path(m(16.2, 2.8), l(16.4, 6.6), l(12.6, 6.8))],
        "back": [path(m(14.5, 6), l(8.5, 12), l(14.5, 18))],
        "forward": [path(m(9.5, 6), l(15.5, 12), l(9.5, 18))],
        "chevron": [path(m(9, 6.5), l(14.5, 12), l(9, 17.5))],
        "speak": [path(m(4, 9.5), l(7.5, 9.5), l(12, 5.5), l(12, 18.5), l(7.5, 14.5), l(4, 14.5), l(4, 9.5)),
                  path(arc(10, 8, 8, 8, 60, -120)), path(arc(9, 5, 13, 14, 60, -120))],
        "folder": [path(m(3.5, 7), l(3.5, 18.5), l(20.5, 18.5), l(20.5, 8.5), l(11.5, 8.5), l(9.5, 6), l(3.5, 6), l(3.5, 7))],
        "file": [path(m(6, 3.5), l(14, 3.5), l(18.5, 8), l(18.5, 20.5), l(6, 20.5), l(6, 3.5)), path(m(14, 3.5), l(14, 8), l(18.5, 8))],
        "note": [path(rr(4.5, 3.5, 15, 17, 2.5)), path(m(8, 8.5), l(16, 8.5)), path(m(8, 12), l(16, 12)), path(m(8, 15.5), l(12.5, 15.5))],
        "export": [path(m(12, 15), l(12, 4)), path(m(8, 8), l(12, 4), l(16, 8)), path(m(5, 13.5), l(5, 19.5), l(19, 19.5), l(19, 13.5))],
        "open": [path(m(13.5, 4.5), l(19.5, 4.5), l(19.5, 10.5)), path(m(19.5, 4.5), l(11, 13)), path(m(17, 14), l(17, 19.5), l(4.5, 19.5), l(4.5, 7), l(10, 7))],
        "pin": [path(el(12, 10, 2.5)), path(m(12, 21), (lambda p: p.cubicTo(7, 15.5, 5.5, 13, 5.5, 10)),
                                          (lambda p: p.cubicTo(5.5, 6.4, 8.4, 3.5, 12, 3.5)),
                                          (lambda p: p.cubicTo(15.6, 3.5, 18.5, 6.4, 18.5, 10)),
                                          (lambda p: p.cubicTo(18.5, 13, 17, 15.5, 12, 21)))],
        "spark": [path(m(12, 4), l(12, 8)), path(m(12, 16), l(12, 20)), path(m(4, 12), l(8, 12)), path(m(16, 12), l(20, 12)),
                  path(m(6.5, 6.5), l(9, 9)), path(m(15, 15), l(17.5, 17.5)), path(m(17.5, 6.5), l(15, 9)), path(m(9, 15), l(6.5, 17.5))],
    }.get(name, [])


_ICONS: dict = {}

_QTA_MAP: dict[str, str] = {
    "overview": "mdi6.view-dashboard-outline",
    "wallet": "mdi6.wallet-outline",
    "code": "mdi6.code-tags",
    "image": "mdi6.image-outline",
    "music": "mdi6.music-note",
    "people": "mdi6.account-group-outline",
    "game": "mdi6.gamepad-variant-outline",
    "cash_in": "mdi6.arrow-bottom-left",
    "cash_out": "mdi6.arrow-top-right",
    "todo": "mdi6.checkbox-marked-circle-outline",
    "kb": "mdi6.book-open-variant-outline",
    "browser": "mdi6.web",
    "alarms": "mdi6.alarm",
    "timer": "mdi6.timer-outline",
    "alert": "mdi6.alert-circle-outline",
    "info": "mdi6.information-outline",
    "battery": "mdi6.battery-medium",
    "heart": "mdi6.heart-pulse",
    "bell": "mdi6.bell-outline",
    "bell_off": "mdi6.bell-off-outline",
    "speaker": "mdi6.speaker",
    "phone": "mdi6.cellphone",
    "laptop": "mdi6.laptop",
    "mouse": "mdi6.mouse",
    "tv": "mdi6.television",
    "bluetooth": "mdi6.bluetooth",
    "usb": "mdi6.usb",
    "block": "mdi6.cancel",
    "calendar": "mdi6.calendar-blank-outline",
    "google": "mdi6.google",
    "apps": "mdi6.apps",
    "link": "mdi6.link-variant",
    "disk": "mdi6.harddisk",
    "memory": "mdi6.brain",
    "history": "mdi6.history",
    "data": "mdi6.database-outline",
    "logs": "mdi6.text-box-outline",
    "settings": "mdi6.cog-outline",
    "search": "mdi6.magnify",
    "plus": "mdi6.plus",
    "close": "mdi6.close",
    "check": "mdi6.check",
    "trash": "mdi6.trash-can-outline",
    "edit": "mdi6.pencil-outline",
    "copy": "mdi6.content-copy",
    "more": "mdi6.dots-vertical",
    "eye": "mdi6.eye-outline",
    "eye_off": "mdi6.eye-off-outline",
    "refresh": "mdi6.refresh",
    "back": "mdi6.chevron-left",
    "forward": "mdi6.chevron-right",
    "chevron": "mdi6.chevron-down",
    "speak": "mdi6.volume-high",
    "folder": "mdi6.folder-outline",
    "file": "mdi6.file-document-outline",
    "note": "mdi6.note-text-outline",
    "export": "mdi6.export-variant",
    "open": "mdi6.open-in-new",
    "pin": "mdi6.pin-outline",
    "pin_off": "mdi6.pin-off-outline",
    "tuck": "mdi6.arrow-collapse-down",
    "expand": "mdi6.arrow-expand-up",
    "keyboard": "mdi6.keyboard-outline",
    "mic": "mdi6.microphone-outline",
    "mic_off": "mdi6.microphone-off",
    "broom": "mdi6.broom",
    "avatar": "mdi6.account-circle-outline",
    "power": "mdi6.power",
    "spark": "mdi6.creation",
    "media": "mdi6.music-note",
    "play": "mdi6.play",
    "pause": "mdi6.pause",
    "skip_prev": "mdi6.skip-previous",
    "skip_next": "mdi6.skip-next",
    "cpu": "mdi6.chip",
    "terminal": "mdi6.console-line",
    "coffee": "mdi6.coffee-outline",
    "video": "mdi6.video-outline",
    "reply": "mdi6.reply",
    "clipboard": "mdi6.clipboard-text-outline",
    "message": "mdi6.message-text-outline",
    "focus": "mdi6.target",
    "menu": "mdi6.menu",
    "send": "mdi6.send-outline",
    "chat": "mdi6.chat-outline",
    "sparkles": "mdi6.creation-outline",
    "palette": "mdi6.palette-outline",
    "mail": "mdi6.email-outline",
    "mail_open": "mdi6.email-open-outline",
    "bolt": "mdi6.lightning-bolt-outline",
    "news": "mdi6.newspaper-variant-outline",
    "record": "mdi6.record-circle-outline",
    "stop": "mdi6.stop-circle-outline",
    "star": "mdi6.star-outline",
    "meeting": "mdi6.account-voice",
    "clock": "mdi6.clock-outline",
    "swap": "mdi6.swap-horizontal",
    "bank": "mdi6.bank-outline",
    "repeat": "mdi6.autorenew",
    "due": "mdi6.calendar-clock-outline",
    "minus": "mdi6.minus",
    "chev_down": "mdi6.chevron-down",
    "chev_up": "mdi6.chevron-up",
    "play_circle": "mdi6.play-circle-outline",
    "webhook": "mdi6.webhook",
    "book": "mdi6.book-open-page-variant-outline",
    "camera": "mdi6.crop-free",
    "battery_charging": "mdi6.battery-charging",
    "headphones": "mdi6.headphones",
    "wifi": "mdi6.wifi",
    "wifi_off": "mdi6.wifi-off",
    "shelf": "mdi6.tray-arrow-down",
    "widgets": "mdi6.widgets-outline",
    "predict": "mdi6.auto-fix",
}


_ICON_CACHE_DIR = None


def _get_icon_cache_dir():
    global _ICON_CACHE_DIR
    if _ICON_CACHE_DIR is None:
        import paths
        d = paths.cache("icons")
        d.mkdir(parents=True, exist_ok=True)
        _ICON_CACHE_DIR = d
    return _ICON_CACHE_DIR


def icon(name: str, color: str | None = None, size: int = 18) -> QIcon:
    color = color or C["dim"]
    key = (name, color, size)
    if key in _ICONS:
        return _ICONS[key]
    p1 = p2 = None
    try:
        cdir = _get_icon_cache_dir()
        safe_c = "".join(ch for ch in str(color) if ch.isalnum())
        p1 = cdir / f"{name}_{safe_c}_{size}_1x.png"
        p2 = cdir / f"{name}_{safe_c}_{size}_2x.png"
        if p1.exists() and p2.exists():
            pm1 = QPixmap(str(p1))
            pm2 = QPixmap(str(p2))
            if not pm1.isNull() and not pm2.isNull():
                pm2.setDevicePixelRatio(2)
                ic = QIcon()
                ic.addPixmap(pm1)
                ic.addPixmap(pm2)
                _ICONS[key] = ic
                return ic
    except Exception:
        p1 = p2 = None

    qta_name = _QTA_MAP.get(name)
    if qta_name:
        try:
            import qtawesome as qta
            src = qta.icon(qta_name, color=color)
            if not src.isNull():
                pm1 = src.pixmap(size, size)
                pm2 = src.pixmap(size * 2, size * 2)
                if not pm1.isNull() and not pm2.isNull():
                    pm2.setDevicePixelRatio(2)
                    ic = QIcon()
                    ic.addPixmap(pm1)
                    ic.addPixmap(pm2)
                    if p1 and p2:
                        try:
                            pm1.save(str(p1), "PNG")
                            pm2.save(str(p2), "PNG")
                        except Exception:
                            pass
                    _ICONS[key] = ic
                    return ic
        except Exception:
            pass
    ic = QIcon()
    pms = []
    for scale in (1, 2):
        pm = QPixmap(int(size * scale), int(size * scale))
        pm.fill(Qt.GlobalColor.transparent)
        pm.setDevicePixelRatio(scale)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.scale(size / 24, size / 24)
        p.setPen(QPen(QColor(color), 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        for path in _icon_paths(name):
            p.drawPath(path)
        p.end()
        ic.addPixmap(pm)
        pms.append(pm)
    if p1 and p2 and len(pms) == 2:
        try:
            pms[0].save(str(p1), "PNG")
            pms[1].save(str(p2), "PNG")
        except Exception:
            pass
    _ICONS[key] = ic
    return ic


def icon_label(name: str, color: str | None = None, size: int = 18) -> QLabel:
    lb = QLabel()
    lb.setPixmap(icon(name, color, size).pixmap(size, size))
    lb.setFixedSize(size, size)
    return lb


# ---------------------------------------------------------------------- text
def esc(s) -> str:
    return str(s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def text(t: str, role: str = "body", wrap: bool = False) -> QLabel:
    lb = QLabel(t)
    lb.setObjectName(role)
    lb.setWordWrap(wrap)
    if wrap:
        lb.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        lb.setMinimumWidth(60)
    return lb


class Elided(QLabel):
    """Single-line label that elides with … instead of widening its parent."""
    def __init__(self, t: str = "", role: str = "body"):
        super().__init__()
        self.setObjectName(role)
        self._full = t
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(40)
        self.setText(t)

    def setText(self, t):
        self._full = str(t or "")
        self._apply()

    def _apply(self):
        fm = QFontMetrics(self.font())
        shown = fm.elidedText(self._full, Qt.TextElideMode.ElideRight, max(20, self.width()))
        super().setText(shown)
        self.setToolTip(self._full if shown != self._full else "")   # full text on hover when cut

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._apply()

    def full(self):
        return self._full


def divider() -> QFrame:
    f = QFrame()
    f.setObjectName("divider")
    return f


def svg_pixmap(path, size: int) -> QPixmap:
    """Crisp pixmap from an SVG file (full colour, HiDPI-aware)."""
    from PyQt6.QtSvg import QSvgRenderer
    pm = QPixmap(size * 2, size * 2)
    pm.fill(Qt.GlobalColor.transparent)
    r = QSvgRenderer(str(path))
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    r.render(p)
    p.end()
    pm.setDevicePixelRatio(2)
    return pm


def google_logo(size: int = 20) -> QPixmap:
    return svg_pixmap(Path(__file__).resolve().parent / "assets" / "icons" / "google_g.svg", size)


class ToggleSwitch(QWidget):
    """iOS-style on/off switch. toggled(bool) fires on click or Space."""
    toggled = pyqtSignal(bool)

    def __init__(self, on: bool = False):
        super().__init__()
        self._on = bool(on)
        self.setFixedSize(46, 26)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def isChecked(self) -> bool:
        return self._on

    def setChecked(self, on: bool):
        self._on = bool(on)
        self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            self._flip()

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._flip()
        else:
            super().keyPressEvent(e)

    def _flip(self):
        self._on = not self._on
        self.update()
        self.toggled.emit(self._on)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(C["primary"] if self._on else C["line2"]))
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        d = r.height() - 6
        x = r.right() - d - 3 if self._on else r.left() + 3
        p.setBrush(QColor("#ffffff"))
        p.drawEllipse(QRectF(x, r.top() + 3, d, d))
        if self.hasFocus():
            p.setPen(QPen(QColor(C["accent"]), 1.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(r, r.height() / 2, r.height() / 2)


class Chip(QLabel):
    """Small tinted label for status / kind. Fixed min width keeps neighbours aligned."""
    def __init__(self, t: str, color: str | None = None, min_w: int = 0, mono: bool = False):
        super().__init__(t)
        self.set(t, color, min_w, mono)

    def set(self, t, color=None, min_w=0, mono=False):
        color = color or C["dim"]
        self.setText(t)
        fam = f"font-family: '{MONO_FONT}';" if mono else ""
        self.setStyleSheet(f"background: {rgba(color, 0.12)}; color: {color}; border: 1px solid {rgba(color, 0.30)};"
                           f"border-radius: 5px; padding: 1px 7px; font-size: 11px; font-weight: 500; {fam}")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        if min_w:
            self.setMinimumWidth(min_w)


class Dot(QLabel):
    def __init__(self, color: str, size: int = 8):
        super().__init__()
        self.setFixedSize(size, size)
        self.set(color)

    def set(self, color):
        self.setStyleSheet(f"background: {color}; border-radius: {self.width() // 2}px;")


# ---------------------------------------------------------------------- buttons
def button(t: str, kind: str = "", cb=None, ico: str | None = None) -> QPushButton:
    b = QPushButton(t)
    if kind:
        b.setObjectName(kind)
    if ico:
        col = C["accent_ink"] if kind == "primary" else ("#1c0a10" if kind == "danger" else C["text"])
        b.setIcon(icon(ico, col, 16))
        b.setIconSize(QSize(16, 16))
    if cb:
        b.clicked.connect(cb)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    return b


class IconButton(QToolButton):
    def __init__(self, ico: str, tip: str = "", cb=None, size: int = 28, color: str | None = None):
        super().__init__()
        self.setObjectName("iconbtn")
        self.setIcon(icon(ico, color or C["dim"], 16))
        self.setIconSize(QSize(16, 16))
        self.setFixedSize(size, size)
        self.setToolTip(tip)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        if cb:
            self.clicked.connect(cb)


class Stepper(QFrame):
    """A number you can type, with big − / + buttons either side (hold to repeat, scroll to change).
    Drop-in for QSpinBox / QDoubleSpinBox: value(), setValue(), setRange(), setSingleStep(),
    setDecimals(), valueChanged."""
    valueChanged = pyqtSignal(float)

    def __init__(self, value: float = 0, lo: float = 0, hi: float = 100, step: float = 1, decimals: int = 0,
                 suffix: str = ""):
        super().__init__()
        self.setObjectName("stepper")
        self._lo, self._hi, self._step, self._dec, self._suffix = lo, hi, step, decimals, suffix
        self._v = float(value)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(3, 1, 3, 1)
        lay.setSpacing(0)
        self.minus = self._btn("minus", "Less", -1)
        self.edit = QLineEdit()
        self.edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.edit.editingFinished.connect(self._typed)
        self.plus = self._btn("plus", "More", 1)
        lay.addWidget(self.minus)
        lay.addWidget(self.edit, 1)
        lay.addWidget(self.plus)
        self.setFixedHeight(42)
        self._show()

    def _btn(self, ico: str, tip: str, sign: int) -> QToolButton:
        b = QToolButton()
        b.setObjectName("stepbtn")
        b.setIcon(icon(ico, C["text"], 16))
        b.setIconSize(QSize(16, 16))
        b.setFixedSize(34, 34)
        b.setToolTip(tip)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setAutoRepeat(True)
        b.setAutoRepeatDelay(400)
        b.setAutoRepeatInterval(70)
        b.clicked.connect(lambda: self.setValue(self._v + sign * self._step, emit=True))
        return b

    # QSpinBox-compatible API
    def value(self):
        return round(self._v, self._dec) if self._dec else int(round(self._v))

    def setRange(self, lo, hi):
        self._lo, self._hi = lo, hi
        self.setValue(self._v)

    def setSingleStep(self, step):
        self._step = step

    def setDecimals(self, d):
        self._dec = d
        self._show()

    def setKeyboardTracking(self, _on):
        pass

    def setValue(self, v, emit: bool = False):
        v = max(self._lo, min(self._hi, float(v)))
        changed = abs(v - self._v) > 1e-12
        self._v = v
        self._show()
        if changed or emit:
            if changed:
                self.valueChanged.emit(self.value())

    def _show(self):
        txt = f"{self._v:.{self._dec}f}" if self._dec else str(int(round(self._v)))
        self.edit.setText(txt + self._suffix)
        self.minus.setEnabled(self._v > self._lo)
        self.plus.setEnabled(self._v < self._hi)

    def _typed(self):
        t = self.edit.text().replace(self._suffix, "").strip().replace(",", ".")
        try:
            self.setValue(float(t))
        except ValueError:
            self._show()

    def wheelEvent(self, e):
        if self.edit.hasFocus() or self.underMouse():
            self.setValue(self._v + (self._step if e.angleDelta().y() > 0 else -self._step))
            e.accept()


class TimePicker(QPushButton):
    """A time field: shows '🕖 07:00 ▾'; click it for a picker with every hour and 5-minute steps.
    timeChanged('HH:MM') fires when you pick."""
    timeChanged = pyqtSignal(str)

    def __init__(self, hhmm: str = "07:00"):
        super().__init__()
        self.setObjectName("timefield")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setIcon(icon("clock", C["dim"], 16))
        self.setIconSize(QSize(16, 16))
        self.setFixedWidth(104)
        self.setToolTip("Click to pick a time")
        self._h, self._m = 7, 0
        self.set_time(hhmm)
        self.clicked.connect(self._open)

    def time_str(self) -> str:
        return f"{self._h:02d}:{self._m:02d}"

    def set_time(self, hhmm: str):
        try:
            h, m = (int(x) for x in hhmm.split(":"))
            self._h, self._m = max(0, min(23, h)), max(0, min(59, m))
        except Exception:
            pass
        self.setText(f" {self.time_str()}")

    def paintEvent(self, e):
        super().paintEvent(e)
        p = QPainter(self)
        pm = icon("chev_down", C["dim"], 14).pixmap(14, 14)
        p.drawPixmap(self.width() - 22, (self.height() - 14) // 2, pm)
        p.end()

    def _open(self):
        pop = QFrame(self, Qt.WindowType.Popup)
        pop.setObjectName("timepop")
        v = QVBoxLayout(pop)
        v.setContentsMargins(12, 10, 12, 12)
        v.setSpacing(6)
        state = {"h": self._h, "m": self._m}
        head = QLabel()
        head.setStyleSheet(f"font-size: 20px; font-weight: 700; color: {C['text']};")
        v.addWidget(head)

        def refresh():
            head.setText(f"{state['h']:02d}:{state['m']:02d}")
            for hh, b in hours.items():
                b.setChecked(hh == state["h"])
            for mm, b in mins.items():
                b.setChecked(mm == state["m"])

        v.addWidget(text("Hour", "micro"))
        hg = QGridLayout()
        hg.setSpacing(3)
        hours, mins = {}, {}
        for hh in range(24):
            b = QPushButton(f"{hh:02d}")
            b.setObjectName("timecell")
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, x=hh: (state.update(h=x), refresh()))
            hours[hh] = b
            hg.addWidget(b, hh // 6, hh % 6)
        v.addLayout(hg)
        v.addWidget(text("Minute", "micro"))
        mg = QGridLayout()
        mg.setSpacing(3)
        for i, mm in enumerate(range(0, 60, 5)):
            b = QPushButton(f":{mm:02d}")
            b.setObjectName("timecell")
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, x=mm: (state.update(m=x), refresh(), done()))
            mins[mm] = b
            mg.addWidget(b, i // 6, i % 6)
        v.addLayout(mg)

        def done():
            changed = (state["h"], state["m"]) != (self._h, self._m)
            self._h, self._m = state["h"], state["m"]
            self.setText(f" {self.time_str()}")
            pop.close()
            if changed:
                self.timeChanged.emit(self.time_str())

        ok = button("Set", "primary", done)
        v.addWidget(ok)
        refresh()
        pop.setFixedWidth(292)
        pop.adjustSize()
        pt = self.mapToGlobal(self.rect().bottomLeft())
        pop.move(pt.x(), pt.y() + 4)
        pop.show()


def overflow_menu(parent: QWidget, items: list) -> IconButton:
    """'⋯' button with a menu. items: [(label, callback, danger?) or None for a separator]."""
    btn = IconButton("more", "More actions", size=32)
    btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
    m = QMenu(btn)
    for it in items:
        if it is None:
            m.addSeparator()
            continue
        lbl, cb, *rest = it
        a = QAction(lbl, m)
        a.triggered.connect(cb)
        if rest and rest[0]:
            f = a.font()
            a.setFont(f)
            a.setProperty("danger", True)
        m.addAction(a)
    btn.setMenu(m)
    return btn


class Segmented(QFrame):
    """Single-row segmented control; emits changed(key)."""
    changed = pyqtSignal(str)

    def __init__(self, options: list[tuple[str, str]], current: str | None = None):
        super().__init__()
        self.setObjectName("segbar")
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        h = QHBoxLayout(self)
        h.setContentsMargins(3, 3, 3, 3)
        h.setSpacing(2)
        self.buttons = {}
        self.labels = dict(options)
        for key, lbl in options:
            b = QPushButton(lbl.replace("&", "&&"))  # & would become a shortcut underline
            b.setObjectName("seg")
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, k=key: self.select(k))
            h.addWidget(b)
            self.buttons[key] = b
        self.current = current or options[0][0]
        self.buttons[self.current].setChecked(True)

    def select(self, key):
        for k, b in self.buttons.items():
            b.setChecked(k == key)
        if key != self.current:
            self.current = key
            self.changed.emit(key)

    def set_counts(self, counts: dict):
        for k, b in self.buttons.items():
            n = counts.get(k)
            b.setText((f"{self.labels[k]}  {n}" if n else self.labels[k]).replace("&", "&&"))


def hscroll(w: QWidget) -> QScrollArea:
    """Wrap a single-row control so it stays horizontal and scrolls sideways on narrow viewports."""
    sc = QScrollArea()
    sc.setWidgetResizable(True)
    sc.setFrameShape(QFrame.Shape.NoFrame)
    sc.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    sc.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
    inner = QWidget()
    h = QHBoxLayout(inner)
    h.setContentsMargins(0, 0, 0, 0)
    h.setSpacing(0)
    h.addWidget(w)
    h.addStretch()
    sc.setWidget(inner)
    sc.setMinimumWidth(0)
    sc.setFixedHeight(w.sizeHint().height() + 8)
    sc.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    return sc


# ---------------------------------------------------------------------- inputs
class SearchField(QLineEdit):
    def __init__(self, placeholder: str = "Search"):
        super().__init__()
        self.setPlaceholderText(placeholder)
        self.addAction(icon("search", C["mute"], 16), QLineEdit.ActionPosition.LeadingPosition)
        self.setClearButtonEnabled(True)


class Composer(QFrame):
    """'Add …' field at the top of a list. parse(text) -> preview string ('' = nothing understood yet);
    submitted(text) fires on Enter or the Add button."""
    submitted = pyqtSignal(str)

    def __init__(self, placeholder: str, parse=None, leading: QWidget | None = None, button_text: str = "Add"):
        super().__init__()
        self.setObjectName("composer")
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.parse = parse
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 2, 6, 2)
        lay.setSpacing(8)
        if leading is None:
            lay.addWidget(icon_label("plus", ACCENT, 16))
        else:                                     # the picker already says what is being added
            lay.setContentsMargins(6, 2, 6, 2)
            leading.setMaximumWidth(104)
            lay.addWidget(leading)
        self.input = QLineEdit()
        self.input.setObjectName("bare")
        self.input.setMinimumWidth(40)
        self.input.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.input.setPlaceholderText(placeholder)
        self.input.returnPressed.connect(self._submit)
        self.input.textChanged.connect(self._preview)
        self.input.installEventFilter(self)
        lay.addWidget(self.input, 1)
        self.hint = Chip("", ACCENT, mono=True)
        self.hint.hide()
        lay.addWidget(self.hint)
        self.btn = button(button_text, "primary", self._submit)
        self.btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        lay.addWidget(self.btn)

    def eventFilter(self, obj, ev):
        from PyQt6.QtCore import QEvent
        if ev.type() in (QEvent.Type.FocusIn, QEvent.Type.FocusOut):
            self.setProperty("focus", "true" if ev.type() == QEvent.Type.FocusIn else "false")
            repolish(self)
        return False

    def _preview(self, t):
        p = self.parse(t) if (self.parse and t.strip()) else ""
        self.hint.setText(f"→ {p}" if p else "")
        self.hint.setVisible(bool(p))

    def _submit(self):
        t = self.input.text().strip()
        if t:
            self.submitted.emit(t)

    def clear(self):
        self.input.clear()


# ---------------------------------------------------------------------- list rows
class Row(QFrame):
    """List row: leading | title + meta | trailing | hover actions. Click -> clicked(data)."""
    clicked = pyqtSignal(object)

    def __init__(self, title: str, meta: str = "", leading: QWidget | None = None,
                 trailing: list | None = None, actions: list | None = None, data=None,
                 tone: str = "", title_role: str = "body", lead_width: int = 0, dim_title: bool = False):
        super().__init__()
        self.setObjectName("row")
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setMinimumHeight(56)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        if tone:
            self.setProperty("tone", tone)
        self.data = data
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 11, 12, 11)
        lay.setSpacing(12)
        if leading is not None:
            if lead_width:
                leading.setFixedWidth(lead_width)
            lay.addWidget(leading, 0, Qt.AlignmentFlag.AlignVCenter)
        mid = QVBoxLayout()
        mid.setSpacing(2)
        self.title = Elided(title, title_role)
        if dim_title:
            self.title.setStyleSheet(f"color: {C['mute']}; text-decoration: line-through;")
        else:
            self.title.setStyleSheet("font-weight: 500;")
        mid.addWidget(self.title)
        self.meta = Elided(meta, "faint")
        self.meta.setVisible(bool(meta))
        mid.addWidget(self.meta)
        lay.addLayout(mid, 1)
        for w in trailing or []:
            lay.addWidget(w, 0, Qt.AlignmentFlag.AlignVCenter)
        self._actions = QWidget()
        al = QHBoxLayout(self._actions)
        al.setContentsMargins(0, 0, 0, 0)
        al.setSpacing(2)
        for a in actions or []:
            al.addWidget(a)
        self._fx = QGraphicsOpacityEffect(self._actions)
        self._fx.setOpacity(0.0)
        self._actions.setGraphicsEffect(self._fx)
        if actions:
            lay.addWidget(self._actions, 0, Qt.AlignmentFlag.AlignVCenter)
        self.setCursor(Qt.CursorShape.PointingHandCursor if data is not None else Qt.CursorShape.ArrowCursor)

    def enterEvent(self, e):
        self._fx.setOpacity(1.0)
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._fx.setOpacity(0.0)
        super().leaveEvent(e)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.data is not None:
            self.clicked.emit(self.data)
        super().mouseReleaseEvent(e)

    def set_selected(self, on: bool):
        self.setProperty("selected", "true" if on else "false")
        repolish(self)


class CheckCircle(QToolButton):
    """Round completion checkbox for tasks."""
    def __init__(self, done: bool = False, cb=None):
        super().__init__()
        self.setFixedSize(22, 22)
        self.setCheckable(True)
        self.setChecked(done)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Mark done" if not done else "Mark not done")
        self.setStyleSheet("QToolButton { background: transparent; border: none; }")
        if cb:
            self.clicked.connect(cb)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(3, 3, 16, 16)
        hover = self.underMouse()
        if self.isChecked():
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(ACCENT))
            p.drawEllipse(r)
            p.setPen(QPen(QColor(C["accent_ink"]), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawPolyline([QPointF(7.2, 11.2), QPointF(9.8, 13.8), QPointF(14.8, 8.4)])
        else:
            p.setPen(QPen(QColor(ACCENT if hover else C["line2"]), 1.5))
            p.setBrush(QColor(rgba(ACCENT, 0.10)) if hover else Qt.BrushStyle.NoBrush)
            p.drawEllipse(r)
            if hover:
                p.setPen(QPen(QColor(ACCENT), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawPolyline([QPointF(7.2, 11.2), QPointF(9.8, 13.8), QPointF(14.8, 8.4)])
        p.end()


class Section(QWidget):
    """Grouped list section: 'TODAY  3' header + rows."""
    def __init__(self, title: str, count: int | None = None, right: QWidget | None = None):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        v = QVBoxLayout(self)
        v.setSizeConstraint(QVBoxLayout.SizeConstraint.SetMinimumSize)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(4)
        h = QHBoxLayout()
        h.setContentsMargins(10, 0, 4, 4)
        h.setSpacing(8)
        h.addWidget(text(title, "micro"))
        if count is not None:
            h.addWidget(text(str(count), "faint"))
        h.addStretch()
        if right is not None:
            h.addWidget(right)
        v.addLayout(h)
        self.rows = QVBoxLayout()
        self.rows.setSpacing(6)
        v.addLayout(self.rows)

    def add(self, w: QWidget):
        self.rows.addWidget(w)
        return w


class EmptyState(QWidget):
    def __init__(self, ico: str, title: str, body: str = "", action: QPushButton | None = None, width: int = 420):
        super().__init__()
        v = QVBoxLayout(self)
        v.setContentsMargins(24, 36, 24, 36)
        v.setSpacing(8)
        v.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        badge = QLabel()
        badge.setFixedSize(44, 44)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setPixmap(icon(ico, C["dim"], 20).pixmap(20, 20))
        badge.setStyleSheet(f"background: {C['surface']}; border: 1px solid {C['line2']}; border-radius: 12px;")
        v.addWidget(badge, 0, Qt.AlignmentFlag.AlignHCenter)
        v.addSpacing(6)
        t = text(title, "heading")
        t.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        v.addWidget(t)
        if body:
            b = QLabel(body)
            b.setObjectName("small")
            b.setWordWrap(True)
            b.setAlignment(Qt.AlignmentFlag.AlignHCenter)
            b.setFixedWidth(min(width, 260))   # grows to `width` once the real space is known (resizeEvent)
            v.addWidget(b, 0, Qt.AlignmentFlag.AlignHCenter)
        self._body, self._body_w = (b if body else None), width
        if action is not None:
            v.addSpacing(6)
            v.addWidget(action, 0, Qt.AlignmentFlag.AlignHCenter)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        # wrap the body to the space actually available (e.g. a narrow inspector)
        if self._body is not None:
            w = max(160, min(self._body_w, self.width() - 48))
            if self._body.width() != w:
                self._body.setFixedWidth(w)
                self._body.setFixedHeight(self._body.heightForWidth(w))


# ---------------------------------------------------------------------- responsive layout
class FlowGrid(QWidget):
    """Grid that picks its column count from its width: as many `min_col`-wide columns as fit,
    rounded down to a count that divides the items evenly (4 -> 4/2/1, 6 -> 6/3/2/1)."""

    def __init__(self, min_col: int = 220, spacing: int = 12, max_cols: int = 0, center: bool = False,
                 even: bool = True):
        super().__init__()
        self.min_col, self.max_cols, self.center, self.even = min_col, max_cols, center, even
        self._items: list[QWidget] = []
        self._cols = 0
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setSpacing(spacing)
        # the grid must not pin its current column count as a minimum width, or it could never reflow
        self._grid.setSizeConstraint(QGridLayout.SizeConstraint.SetNoConstraint)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

    def minimumSizeHint(self) -> QSize:
        return QSize(min(self.min_col, 160), super().minimumSizeHint().height())

    def _height_for(self, width: int) -> int:
        cols = self._fit(width)
        rows = -(-len(self._items) // cols) if self._items else 0
        sp = self._grid.spacing()
        col_w = max(1, (width - sp * (cols - 1)) // cols)

        def h(w: QWidget) -> int:
            # wrapped text reports a tall sizeHint at its narrow natural width: ask at the real column width
            hw = w.heightForWidth(col_w) if w.hasHeightForWidth() else -1
            return max(hw if hw > 0 else w.sizeHint().height(), w.minimumHeight())

        row_h = max((h(w) for w in self._items), default=0)
        return rows * row_h + max(0, rows - 1) * sp

    def clear(self):
        for w in self._items:
            self._grid.removeWidget(w)
            w.setParent(None)
            w.deleteLater()
        self._items = []
        self._relayout(force=True)

    def add(self, w: QWidget):
        self._items.append(w)
        self._relayout(force=True)
        self.setMinimumHeight(self._height_for(self.width() if self.width() > 50 else 1200))

    def _fit(self, width: int) -> int:
        n = len(self._items)
        if not n:
            return 1
        sp = self._grid.spacing()
        cols = max(1, min(n, (width + sp) // (self.min_col + sp)))
        if self.max_cols:
            cols = min(cols, self.max_cols)
        while self.even and cols > 1 and n % cols:
            cols -= 1
        return cols

    def _relayout(self, force: bool = False):
        cols = self._fit(self.width() if self.width() > 50 else 1200)
        if cols == self._cols and not force:
            return
        self._cols = cols
        for w in self._items:
            self._grid.removeWidget(w)
        for c in range(self._grid.columnCount()):
            self._grid.setColumnStretch(c, 0)
        align = Qt.AlignmentFlag.AlignHCenter if self.center else Qt.AlignmentFlag(0)
        for i, w in enumerate(self._items):
            self._grid.addWidget(w, i // cols, i % cols, align)
        for c in range(cols):
            self._grid.setColumnStretch(c, 1)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._relayout()
        # Own the height: the parent layout may size us before the column count is known, so set
        # the minimum for the current width and re-place the rows in our actual rectangle.
        need = self._height_for(self.width())
        if need > 0 and self.height() != need:
            self.setFixedHeight(need)
            self.updateGeometry()
        self._grid.setGeometry(self.rect())


class AdaptiveBox(QWidget):
    """Side-by-side above `breakpoint` px wide, stacked below it."""

    def __init__(self, breakpoint: int = 900, spacing: int = 14):
        super().__init__()
        self.breakpoint = breakpoint
        self.box = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self.box.setContentsMargins(0, 0, 0, 0)
        self.box.setSpacing(spacing)

    @property
    def stacked(self) -> bool:
        return self.box.direction() == QBoxLayout.Direction.TopToBottom

    def resizeEvent(self, e):
        super().resizeEvent(e)
        want = (QBoxLayout.Direction.TopToBottom if self.width() < self.breakpoint
                else QBoxLayout.Direction.LeftToRight)
        if self.box.direction() != want:
            self.box.setDirection(want)


def clear_layout(layout):
    while layout.count():
        it = layout.takeAt(0)
        w = it.widget()
        if w is not None:
            w.setParent(None)
            w.deleteLater()
        elif it.layout() is not None:
            clear_layout(it.layout())


# ---------------------------------------------------------------------- feedback
class Toast(QFrame):
    """Bottom-centre message with an optional action (e.g. Undo). One at a time per window."""
    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("toast")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 8, 8, 8)
        lay.setSpacing(12)
        self.msg = text("", "body")
        lay.addWidget(self.msg)
        self.action = button("", "link")
        self.action.hide()
        lay.addWidget(self.action)
        self.hide()
        self._timer = QTimer(self, singleShot=True, timeout=self.hide)
        self._cb = None
        self.action.clicked.connect(self._do)

    def _do(self):
        self.hide()
        if self._cb:
            self._cb()

    def show_msg(self, message: str, action: str = "", cb=None, ms: int = 4500):
        self.msg.setText(message)
        self._cb = cb
        self.action.setText(action)
        self.action.setVisible(bool(action))
        self.adjustSize()
        p = self.parentWidget()
        self.move((p.width() - self.width()) // 2, p.height() - self.height() - 28)
        self.raise_()
        self.show()
        self._timer.start(ms)


def toast(widget: QWidget, message: str, action: str = "", cb=None):
    win = widget.window()
    t = getattr(win, "_toast", None)
    if t is None:
        t = Toast(win)
        win._toast = t
    t.show_msg(message, action, cb)


class Sheet(QDialog):
    """The Hub's dialog: a floating card over a dimmed window, with an icon, a title and a line of explanation,
    labelled fields with hints and inline errors, and the buttons along the bottom.

        d = Sheet(parent, "New note", "Saved to your knowledge base.", ico="note")
        d.add_text("title", "Title", "e.g. Wi-Fi password", required="Give it a title")
        d.add_multiline("body", "Note")
        values = d.ask()        # dict, or None when cancelled; values["_extra"] is True for the left-hand button
    """

    def __init__(self, parent, title: str, subtitle: str = "", ico: str = "edit", accent: str | None = None,
                 confirm: str = "Save", danger: bool = False, extra: str = "", width: int = 440,
                 cancel: str = "Cancel", scroll: int = 0, modal: bool = True, standalone: bool = False):
        """scroll: put the fields in a scrolling area this many pixels tall (long forms).
        modal=False: a floating card you show() yourself. standalone: carry the Hub's stylesheet with it, for a
        dialog raised outside the Hub window."""
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(modal)
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setStyleSheet(
            (QSS if standalone else "") +
            f"QDialog {{ background: transparent; }}"
            f"QScrollArea#sheetscroll, QScrollArea#sheetscroll > QWidget > QWidget {{ background: transparent; }}"
            f"QLabel#sheetgroup {{ color: {C['accent']}; font-size: 13px; font-weight: 600; }}"
            f"QLabel#sheetquote {{ background: {C['field']}; color: {C['dim']}; border: 1px solid {C['line']};"
            f" border-radius: 12px; padding: 9px 12px; font-size: 13px; }}"
            f"QListWidget {{ background: {C['field']}; border: 1px solid {C['line2']}; border-radius: 12px;"
            f" padding: 4px; outline: none; }}"
            f"QListWidget::item {{ padding: 8px 10px; border-radius: 8px; }}"
            f"QListWidget::item:selected {{ background: {rgba(C['accent'], 0.16)}; color: {C['text']}; }}"
            f"QFrame#sheet {{ background: {C['panel']}; border: 1px solid {C['line2']}; border-radius: 22px; }}"
            f"QLabel#sheethint {{ color: {C['mute']}; font-size: 12px; }}"
            f"QLabel#sheethint[error=\"true\"] {{ color: {C['bad']}; }}"
            f"QLineEdit[error=\"true\"], QPlainTextEdit[error=\"true\"] {{ border-color: {C['bad']}; }}"
            f"QPushButton#sheetextra {{ background: transparent; border: none; color: {C['bad']}; padding: 0 6px; }}"
            f"QPushButton#sheetextra:hover {{ color: {C['text']}; }}"
            f"QToolButton#iconbtn {{ background: transparent; border: none; border-radius: 15px; min-width: 30px;"
            f" min-height: 30px; }}"
            f"QToolButton#iconbtn:hover {{ background: {C['hover']}; }}")
        self._get, self._checks, self._first = {}, [], None
        self._extra_hit = False
        accent = accent or (C["bad"] if danger else C["accent"])

        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 22, 28, 34)        # room for the shadow
        card = QFrame()
        card.setObjectName("sheet")
        card.setFixedWidth(width)
        shadow = QGraphicsDropShadowEffect(card)
        shadow.setBlurRadius(44)
        shadow.setOffset(0, 12)
        shadow.setColor(QColor(0, 0, 0, 70))
        card.setGraphicsEffect(shadow)
        outer.addWidget(card)
        self._card = card
        v = QVBoxLayout(card)
        v.setContentsMargins(24, 22, 24, 20)
        v.setSpacing(0)

        head = QHBoxLayout()
        head.setSpacing(14)
        tile = QLabel()
        tile.setFixedSize(42, 42)
        tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tile.setPixmap(icon(ico, accent, 20).pixmap(20, 20))
        tile.setStyleSheet(f"background: {rgba(accent, 0.14)}; border-radius: 13px;")
        head.addWidget(tile, 0, Qt.AlignmentFlag.AlignTop)
        tv = QVBoxLayout()
        tv.setSpacing(3)
        tv.addWidget(text(title, "title", wrap=True))
        if subtitle:
            tv.addWidget(text(subtitle, "small", wrap=True))
        head.addLayout(tv, 1)
        x = IconButton("close", "Close (Esc)", self.reject, size=30)
        x.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        head.addWidget(x, 0, Qt.AlignmentFlag.AlignTop)
        v.addLayout(head)

        self.form = QVBoxLayout()
        self.form.setSpacing(16)
        if scroll:
            v.addSpacing(18)
            sc = QScrollArea()
            sc.setObjectName("sheetscroll")
            sc.setWidgetResizable(True)
            sc.setFrameShape(QFrame.Shape.NoFrame)
            sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            sc.setFixedHeight(scroll)
            inner = QWidget()
            inner.setLayout(self.form)
            self.form.setContentsMargins(0, 2, 12, 2)
            sc.setWidget(inner)
            v.addWidget(sc)
        else:
            self.form.setContentsMargins(0, 20, 0, 0)
            v.addLayout(self.form)

        v.addSpacing(22)
        v.addWidget(divider())
        v.addSpacing(16)
        foot = QHBoxLayout()
        foot.setSpacing(10)
        self.foot = foot
        if extra:
            self.extra_btn = button(extra, "sheetextra", self._extra)
            self.extra_btn.setAutoDefault(False)
            foot.addWidget(self.extra_btn)
        foot.addStretch()
        self.cancel_btn = button(cancel, "", self.reject)
        self.cancel_btn.setAutoDefault(False)
        self.cancel_btn.setMinimumWidth(92)
        foot.addWidget(self.cancel_btn)
        self.ok = button(confirm.replace("&", "&&"), "danger" if danger else "primary", self._submit)
        self.ok.setDefault(True)
        self.ok.setMinimumWidth(108)
        foot.addWidget(self.ok)
        v.addLayout(foot)

    # ---- fields
    def add_group(self, title: str, right: QWidget | None = None):
        """A heading that starts a group of fields in a long form."""
        h = QHBoxLayout()
        h.addWidget(text(title, "sheetgroup"))
        h.addStretch()
        if right is not None:
            h.addWidget(right)
        self.form.addLayout(h)

    def add_field(self, label: str, body, hint: str = "", optional: bool = False) -> QLabel:
        """Any widget or layout under a field label; returns its hint label."""
        return self._field(label, body, hint, optional)

    def fit(self):
        """Resize to the contents after fields were added or removed."""
        QTimer.singleShot(0, self._fit_now)

    def _fit_now(self):
        # not adjustSize(): that caps a window at two-thirds of the screen and squashes a tall form
        self.layout().activate()
        self.resize(self.sizeHint())

    def _field(self, label: str, body, hint: str = "", optional: bool = False) -> QLabel:
        box = QVBoxLayout()
        box.setSpacing(6)
        lh = QHBoxLayout()
        lh.setSpacing(6)
        lh.addWidget(text(label, "micro"))
        if optional:
            lh.addWidget(text("optional", "sheethint"))
        lh.addStretch()
        box.addLayout(lh)
        if isinstance(body, QWidget):
            box.addWidget(body)
        else:
            box.addLayout(body)
        hl = text(hint, "sheethint", wrap=True)
        hl.setVisible(bool(hint))
        hl._base = hint
        box.addWidget(hl)
        self.form.addLayout(box)
        return hl

    @staticmethod
    def _hint(hl: QLabel, msg: str = "", error: bool = False, edit: QLineEdit | None = None):
        msg = msg or hl._base
        hl.setText(msg)
        hl.setVisible(bool(msg))
        for w in (hl, edit):
            if w is not None and bool(w.property("error")) != error:
                w.setProperty("error", error)
                repolish(w)

    def _edit(self, placeholder: str, value: str) -> QLineEdit:
        e = QLineEdit(value or "")
        e.setPlaceholderText(placeholder)
        if self._first is None:
            self._first = e
        return e

    def add_text(self, key, label, placeholder="", value="", hint="", required: str = "", tag_optional: bool = True,
                 strip: bool = True):
        """One-line field. `required` is the message shown when it's left empty."""
        e = self._edit(placeholder, value)
        hl = self._field(label, e, hint, optional=tag_optional and not required)
        e.textChanged.connect(lambda _: self._hint(hl, edit=e))
        self._get[key] = (lambda: e.text().strip()) if strip else e.text
        if required:
            self._checks.append((e, hl, lambda: "" if e.text().strip() else required))
        return e

    def add_multiline(self, key, label, placeholder="", value="", hint="", height: int = 120):
        from PyQt6.QtWidgets import QPlainTextEdit
        e = QPlainTextEdit()
        e.setPlaceholderText(placeholder)
        e.setPlainText(value or "")
        e.setMinimumHeight(height)
        e.setTabChangesFocus(True)
        if self._first is None:
            self._first = e
        self._field(label, e, hint)
        self._get[key] = e.toPlainText
        return e

    def add_combo(self, key, label, options: list, current: str = "", hint: str = "", optional: bool = False):
        """A dropdown. options: [(value, text)]; returns the chosen value."""
        from PyQt6.QtWidgets import QComboBox
        cb = QComboBox()
        for val, lbl in options:
            cb.addItem(lbl, val)
        cb.setCurrentIndex(max(0, cb.findData(current)))
        cb.setMinimumHeight(44)             # the stylesheet's height isn't in its size hint until it is shown
        cb.hint = self._field(label, cb, hint, optional=optional)
        self._get[key] = cb.currentData
        return cb

    def add_choice(self, key, label, options: list, current: str = "", hint: str = ""):
        seg = Segmented(options, current if current in dict(options) else options[0][0])
        row = QHBoxLayout()
        row.addWidget(seg)
        row.addStretch()
        self._field(label, row, hint)
        self._get[key] = lambda: seg.current
        return seg

    def add_note(self, msg: str):
        self.form.addWidget(text(msg, "desc", wrap=True))

    # ---- behaviour
    def _submit(self):
        bad = None
        for e, hl, check in self._checks:
            err = check()
            if err:
                self._hint(hl, err, True, e)
                bad = bad or e
        if bad is not None:
            bad.setFocus()
            bad.selectAll()
            return
        self.accept()

    def _extra(self):
        self._extra_hit = True
        self.accept()

    def values(self) -> dict:
        out = {k: g() for k, g in self._get.items()}
        out["_extra"] = self._extra_hit
        return out

    def mousePressEvent(self, e):        # drag the card by any empty part of it
        if e.button() == Qt.MouseButton.LeftButton and self.windowHandle() is not None:
            self.windowHandle().startSystemMove()
        super().mousePressEvent(e)

    def showEvent(self, e):
        super().showEvent(e)
        win = self.parentWidget().window() if self.parentWidget() else None
        scr = self.screen()
        g = win.frameGeometry() if win is not None else scr.availableGeometry() if scr is not None else None
        if g is not None:
            self._fit_now()
            self.move(g.center().x() - self.width() // 2, g.center().y() - self.height() // 2)
        if self._first is not None:
            self._first.setFocus()
            if isinstance(self._first, QLineEdit):
                self._first.selectAll()
            elif hasattr(self._first, "moveCursor"):    # a draft: carry on typing at the end of it
                self._first.moveCursor(self._first.textCursor().MoveOperation.End)

    def exec(self):
        """Run it modally over a dimmed window (or, opened from another dialog, over that dialog's dimmed card)."""
        win = self.parentWidget().window() if self.parentWidget() else None
        host = win._card if isinstance(win, Sheet) else win
        scrim = None
        if host is not None:
            scrim = QWidget(host)
            scrim.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
            scrim.setStyleSheet("background: rgba(8, 10, 18, 0.38);"
                                + ("border-radius: 22px;" if host is not win else ""))
            scrim.setGeometry(host.rect())
            scrim.show()
            scrim.raise_()
        try:
            return super().exec()
        finally:
            if scrim is not None:
                scrim.setParent(None)
                scrim.deleteLater()

    def ask(self) -> dict | None:
        """Show it; the values, or None when cancelled."""
        return self.values() if self.exec() == QDialog.DialogCode.Accepted else None

    @classmethod
    def confirm(cls, parent, title: str, body: str, confirm: str = "Delete", danger: bool = True,
                ico: str | None = None) -> bool:
        d = Sheet(parent, title, body, ico=ico or ("trash" if danger else "check"), confirm=confirm, danger=danger)
        return d.ask() is not None


class Confirm:
    """Confirmation in the Hub dialog style: title, explanation, Cancel + (danger) confirm button."""
    @staticmethod
    def ask(parent, title, body, confirm="Delete", danger=True) -> bool:
        return Sheet.confirm(parent, title, body, confirm, danger)


class FormDialog:
    """Small form in the Hub dialog style. fields: [(key, label, placeholder, multiline, value)] -> dict or None."""
    @staticmethod
    def ask(parent, title, fields, confirm="Save"):
        d = Sheet(parent, title, confirm=confirm, width=520 if any(f[3] for f in fields) else 460)
        for key, lbl, ph, multi, val in fields:
            if multi:
                d.add_multiline(key, lbl, ph, val or "")
            else:
                d.add_text(key, lbl, ph, val or "", tag_optional=False, strip=False)
        v = d.ask()
        if v is not None:
            v.pop("_extra", None)
        return v


# ---------------------------------------------------------------------- inspector
class Inspector(QFrame):
    """Right-hand detail panel built from labelled sections."""
    def __init__(self, width: int = 380):
        super().__init__()
        self.setObjectName("inspector")
        self.setFixedWidth(width)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        from PyQt6.QtWidgets import QScrollArea
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.Shape.NoFrame)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner = QWidget()
        inner.setStyleSheet("background: transparent;")
        self.v = QVBoxLayout(inner)
        self.v.setContentsMargins(22, 22, 22, 22)
        self.v.setSpacing(18)
        sc.setWidget(inner)
        outer.addWidget(sc)

    def clear(self):
        clear_layout(self.v)

    def add(self, w):
        self.v.addWidget(w)
        return w

    def section(self, title: str, body: QWidget | str, mono: bool = False):
        box = QWidget()
        b = QVBoxLayout(box)
        b.setContentsMargins(0, 0, 0, 0)
        b.setSpacing(6)
        b.addWidget(text(title, "micro"))
        if isinstance(body, str):
            lb = text(esc(body) if not mono else body, "mono" if mono else "body", wrap=True)
            lb.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            b.addWidget(lb)
        else:
            b.addWidget(body)
        self.v.addWidget(box)
        return box

    def kv(self, pairs: list[tuple[str, str]]) -> QWidget:
        w = QWidget()
        g = QVBoxLayout(w)
        g.setContentsMargins(0, 0, 0, 0)
        g.setSpacing(6)
        for k, val in pairs:
            h = QHBoxLayout()
            kl = text(k, "faint")
            kl.setFixedWidth(110)
            h.addWidget(kl)
            vl = text(esc(val), "small", wrap=True)
            vl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            h.addWidget(vl, 1)
            g.addLayout(h)
        return w


# ---------------------------------------------------------------------- Delilah Design System (Cards & Analytics)
TYPE_SCALE: dict[str, int] = {
    "display": 22,
    "kpi":     20,
    "title":   16,
    "heading": 14,
    "body":    13,
    "small":   12,
    "caption": 11,
    "micro":   10,
}


def _px_font(family: str, px: int, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    f = QFont(family)
    f.setPixelSize(px)
    f.setWeight(weight)
    return f


CARD_GRADIENTS: dict[str, tuple[str, str]] = {
    "violet":   ("#8b5cf6", "#6366f1"),
    "sky":      ("#3b82f6", "#0ea5e9"),
    "amber":    ("#f59e0b", "#f97316"),
    "rose":     ("#ec4899", "#a855f7"),
    "emerald":  ("#10b981", "#059669"),
    "obsidian": ("#1e293b", "#0f172a"),
}


class GradientHeroCard(QWidget):
    """Multi-colored gradient KPI card with glossy highlight, icon badge, and progress bar."""
    clicked = pyqtSignal()

    def __init__(self, title: str, value: str = "—", subtitle: str = "",
                 progress: float = 0.0, gradient: str = "violet",
                 icon_name: str = "spark", badge: str = "", compact: bool = False):
        super().__init__()
        self._title = title
        self._value = value
        self._subtitle = subtitle
        self._progress = max(0.0, min(1.0, float(progress)))
        self._gradient = gradient
        self._icon_name = icon_name
        self._badge = badge
        self._hover = False
        self._compact = compact
        h = 108 if compact else 132
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setMinimumHeight(h)
        self.setMaximumHeight(h + 6)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_data(self, value: str, subtitle: str = "", progress: float = 0.0, badge: str = ""):
        self._value = value
        self._subtitle = subtitle
        self._progress = max(0.0, min(1.0, float(progress)))
        self._badge = badge
        self.update()

    def enterEvent(self, e):
        self._hover = True
        self.update()

    def leaveEvent(self, e):
        self._hover = False
        self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()

    def paintEvent(self, _):
        from PyQt6.QtGui import QLinearGradient, QRadialGradient
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        path = QPainterPath()
        path.addRoundedRect(r, 16, 16)

        c1, c2 = CARD_GRADIENTS.get(self._gradient, CARD_GRADIENTS["violet"])
        grad = QLinearGradient(r.topLeft(), r.bottomRight())
        grad.setColorAt(0.0, QColor(c1))
        grad.setColorAt(1.0, QColor(c2))
        p.fillPath(path, grad)

        # Subtle top-right glossy radial highlight
        p.setClipPath(path)
        glow = QRadialGradient(QPointF(r.right() - 18, r.top() + 18), r.width() * 0.55)
        glow.setColorAt(0.0, QColor(255, 255, 255, 48 if self._hover else 34))
        glow.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.fillRect(r, glow)
        p.setClipping(False)

        if self._hover:
            p.setPen(QPen(QColor(255, 255, 255, 110), 1.4))
            p.drawPath(path)

        # Icon badge (top-left)
        top_pad = 12 if self._compact else 16
        ic_bg = QRectF(r.left() + 18, r.top() + top_pad, 26, 26)
        ic_path = QPainterPath()
        ic_path.addRoundedRect(ic_bg, 8, 8)
        p.fillPath(ic_path, QColor(255, 255, 255, 42))
        pm = icon(self._icon_name, "#ffffff", 14).pixmap(14, 14)
        p.drawPixmap(QRectF(ic_bg.center().x() - 7, ic_bg.center().y() - 7, 14, 14), pm, QRectF(pm.rect()))

        # Title next to icon
        p.setFont(_px_font(UI_FONT, TYPE_SCALE["body"], QFont.Weight.DemiBold))
        p.setPen(QColor(255, 255, 255, 232))
        title_w = r.right() - (ic_bg.right() + 10) - (96 if self._badge else 14)
        p.drawText(QRectF(ic_bg.right() + 10, r.top() + top_pad, title_w, 26),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   p.fontMetrics().elidedText(self._title, Qt.TextElideMode.ElideRight, int(title_w)))

        # Optional top-right badge pill
        if self._badge:
            p.setFont(_px_font(UI_FONT, TYPE_SCALE["caption"], QFont.Weight.Bold))
            bw = p.fontMetrics().horizontalAdvance(self._badge) + 14
            br = QRectF(r.right() - bw - 16, r.top() + top_pad + 3, bw, 20)
            bp = QPainterPath()
            bp.addRoundedRect(br, 10, 10)
            p.fillPath(bp, QColor(255, 255, 255, 44))
            p.setPen(QColor(255, 255, 255))
            p.drawText(br, Qt.AlignmentFlag.AlignCenter, self._badge)

        # Crisp balanced KPI Value
        val_y = r.top() + (42 if self._compact else 50)
        p.setFont(_px_font(UI_FONT, TYPE_SCALE["kpi"], QFont.Weight.Bold))
        p.setPen(QColor(255, 255, 255))
        p.drawText(QRectF(r.left() + 18, val_y, r.width() - 36, 24),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self._value)

        # Subtitle
        sub_y = r.top() + (68 if self._compact else 78)
        p.setFont(_px_font(UI_FONT, TYPE_SCALE["small"], QFont.Weight.Normal))
        p.setPen(QColor(255, 255, 255, 205))
        sub_el = p.fontMetrics().elidedText(self._subtitle, Qt.TextElideMode.ElideRight, int(r.width() - 36))
        p.drawText(QRectF(r.left() + 18, sub_y, r.width() - 36, 17),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, sub_el)

        # 4-segment progress bar (Sample 1 style)
        seg_y = r.bottom() - (11.0 if self._compact else 16.0)
        seg_gap = 5.0
        seg_w = (r.width() - 36.0 - 3 * seg_gap) / 4.0
        filled_segs = self._progress * 4.0
        for si in range(4):
            sx = r.left() + 18.0 + si * (seg_w + seg_gap)
            sr = QRectF(sx, seg_y, seg_w, 4.5)
            sp = QPainterPath()
            sp.addRoundedRect(sr, 2.25, 2.25)
            p.fillPath(sp, QColor(255, 255, 255, 62))
            seg_fill = max(0.0, min(1.0, filled_segs - si))
            if seg_fill > 0.02:
                fr = QRectF(sx, seg_y, max(4.5, seg_w * seg_fill), 4.5)
                fp = QPainterPath()
                fp.addRoundedRect(fr, 2.25, 2.25)
                p.fillPath(fp, QColor(255, 255, 255, 240))


class RingGauge(QWidget):
    """Circular efficiency donut gauge (Sample 2 style)."""

    def __init__(self, label: str, pct: int = 0, color: str = "#6366f1", size: int = 68):
        super().__init__()
        self._label = label
        self._pct = max(0, min(100, int(pct)))
        self._color = color
        self._sz = size
        self.setMinimumSize(size + 18, size + 28)

    def set_value(self, pct: int, label: str | None = None):
        self._pct = max(0, min(100, int(pct)))
        if label is not None:
            self._label = label
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        cx = self.width() / 2.0
        r = self._sz / 2.0 - 5.0
        arc_rect = QRectF(cx - r, 6.0, 2 * r, 2 * r)

        # Track ring
        p.setPen(QPen(QColor(C["line2"]), 6.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawArc(arc_rect, 0, 360 * 16)

        # Active arc
        if self._pct > 0:
            p.setPen(QPen(QColor(self._color), 6.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawArc(arc_rect, 90 * 16, -int((self._pct / 100.0) * 360 * 16))

        # Center percentage
        p.setFont(_px_font(MONO_FONT, TYPE_SCALE["heading"], QFont.Weight.Bold))
        p.setPen(QColor(C["text"]))
        p.drawText(arc_rect, Qt.AlignmentFlag.AlignCenter, f"{self._pct}%")

        # Bottom label
        p.setFont(_px_font(UI_FONT, TYPE_SCALE["small"], QFont.Weight.Medium))
        p.setPen(QColor(C["dim"]))
        p.drawText(QRectF(0, arc_rect.bottom() + 4, self.width(), 18),
                   Qt.AlignmentFlag.AlignCenter, self._label)


class HorizontalProgressBars(QWidget):
    """Pill-shaped horizontal bar analytics (Sample 2 Gantt/progress bar aesthetic)."""

    def __init__(self, rows: list[tuple[str, float, str, str]] | None = None):
        super().__init__()
        self._rows: list[tuple[str, float, str, str]] = rows or []  # (label, pct_0_1, right_txt, hex_color)
        self.setMinimumHeight(148)

    def set_rows(self, rows: list[tuple[str, float, str, str]]):
        self._rows = rows[:5]
        self.setMinimumHeight(max(80, len(self._rows) * 34 + 8))
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self._rows:
            p.setPen(QColor(C["mute"]))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No app activity tracked yet.")
            return

        y = 4.0
        label_w = min(132.0, max(78.0, self.width() * 0.34))
        for idx, (lbl, pct, right_txt, col_hex) in enumerate(self._rows):
            row_h = 26.0
            bar_x = label_w + 8.0
            bar_w = max(44.0, self.width() - bar_x - 8.0)

            # Circular monogram badge
            badge_r = QRectF(2.0, y + 3.0, 20.0, 20.0)
            bp = QPainterPath()
            bp.addEllipse(badge_r)
            p.fillPath(bp, QColor(col_hex))
            p.setFont(_px_font(UI_FONT, TYPE_SCALE["micro"], QFont.Weight.Bold))
            p.setPen(QColor("#ffffff"))
            p.drawText(badge_r, Qt.AlignmentFlag.AlignCenter, (lbl[:1] or "?").upper())

            # App name
            p.setFont(_px_font(UI_FONT, TYPE_SCALE["body"], QFont.Weight.Medium))
            p.setPen(QColor(C["text"]))
            el = p.fontMetrics().elidedText(lbl, Qt.TextElideMode.ElideRight, int(label_w - 28))
            p.drawText(QRectF(28.0, y, label_w - 28.0, row_h),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, el)

            # Pill track
            tr = QRectF(bar_x, y + 3.0, bar_w, 20.0)
            tp = QPainterPath()
            tp.addRoundedRect(tr, 10.0, 10.0)
            c_col = QColor(col_hex)
            c_col.setAlpha(42)
            p.fillPath(tp, c_col)

            # Pill fill
            frac = max(0.06, min(1.0, float(pct)))
            fill_w = max(12.0, bar_w * frac)
            fr = QRectF(bar_x, y + 3.0, fill_w, 20.0)
            fp = QPainterPath()
            fp.addRoundedRect(fr, 10.0, 10.0)
            p.fillPath(fp, QColor(col_hex))

            # Value text: inside fill if wide enough, else cleanly to the right of fill
            p.setFont(_px_font(MONO_FONT, TYPE_SCALE["caption"], QFont.Weight.Bold))
            tw = p.fontMetrics().horizontalAdvance(right_txt) + 14
            if fill_w >= tw:
                p.setPen(QColor("#ffffff"))
                p.drawText(fr.adjusted(0, 0, -8, 0),
                           Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, right_txt)
            else:
                p.setPen(QColor(C["text"]))
                p.drawText(QRectF(fr.right() + 6, y + 3.0, max(24.0, tr.right() - fr.right() - 6), 20.0),
                           Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, right_txt)
            y += 34.0


class MiniBarChart(QWidget):
    """Vertical rounded pill bar chart (Sample 2 Completed Tasks aesthetic)."""

    def __init__(self):
        super().__init__()
        self._bars: list[tuple[str, float, str, str]] = []  # (label, val, val_txt, color_hex)
        self.setMinimumHeight(124)

    def set_bars(self, bars: list[tuple[str, float, str, str]]):
        self._bars = bars[-7:]
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self._bars:
            p.setPen(QColor(C["mute"]))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Not enough daily history yet.")
            return
        max_v = max((v for _, v, _, _ in self._bars), default=1.0) or 1.0
        n = len(self._bars)
        slot_w = self.width() / max(1, n)
        bar_w = min(22.0, slot_w * 0.48)
        top_y = 8.0
        chart_h = max(44.0, self.height() - 44.0)

        for i, (lbl, val, vtxt, col_hex) in enumerate(self._bars):
            cx = i * slot_w + slot_w / 2.0
            bx = cx - bar_w / 2.0
            # Background track
            tr = QRectF(bx, top_y, bar_w, chart_h)
            tp = QPainterPath()
            tp.addRoundedRect(tr, bar_w / 2.0, bar_w / 2.0)
            c_bg = QColor(col_hex)
            c_bg.setAlpha(45)
            p.fillPath(tp, c_bg)

            # Active bar
            bh = max(bar_w, (val / max_v) * chart_h) if val > 0 else 0.0
            if bh > 0:
                fr = QRectF(bx, top_y + chart_h - bh, bar_w, bh)
                fp = QPainterPath()
                fp.addRoundedRect(fr, bar_w / 2.0, bar_w / 2.0)
                p.fillPath(fp, QColor(col_hex))

            # Value & day label (compact when narrow so adjacent columns never overlap)
            v_disp = vtxt
            l_disp = lbl
            if slot_w < 38:
                v_disp = f"{round(val)}h" if val >= 1.0 else ("0" if val <= 0 else vtxt)
                l_disp = lbl[:1] if len(lbl) > 2 else lbl
            p.setFont(_px_font(MONO_FONT, TYPE_SCALE["micro"], QFont.Weight.Bold))
            p.setPen(QColor(C["text"]))
            p.drawText(QRectF(i * slot_w, top_y + chart_h + 4, slot_w, 15),
                       Qt.AlignmentFlag.AlignCenter, v_disp)

            p.setFont(_px_font(UI_FONT, TYPE_SCALE["caption"], QFont.Weight.Normal))
            p.setPen(QColor(C["mute"]))
            p.drawText(QRectF(i * slot_w, top_y + chart_h + 19, slot_w, 15),
                       Qt.AlignmentFlag.AlignCenter, l_disp)


class CalendarGridWidget(QWidget):
    """Interactive Week Time-Grid & Month Calendar widget (Delilah Design System)."""
    slot_clicked = pyqtSignal(object)   # datetime.datetime
    event_clicked = pyqtSignal(object)  # event dict

    def __init__(self):
        super().__init__()
        import datetime as _dt
        self._mode = "week"  # "week" | "month"
        self._anchor = _dt.date.today()
        self._events: list[dict] = []
        self._hit_events: list[tuple[QRectF, dict]] = []
        self._hit_slots: list[tuple[QRectF, object]] = []
        self.setMinimumHeight(460)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_mode(self, mode: str):
        self._mode = "month" if mode == "month" else "week"
        self.update()

    def set_anchor(self, day):
        self._anchor = day
        self.update()

    def set_events(self, events: list[dict]):
        self._events = list(events or [])
        self.update()

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton:
            return
        pt = QPointF(e.position())
        for rect, ev in reversed(self._hit_events):
            if rect.contains(pt):
                self.event_clicked.emit(ev)
                return
        for rect, dt_obj in self._hit_slots:
            if rect.contains(pt):
                self.slot_clicked.emit(dt_obj)
                return

    def paintEvent(self, _):
        import calendar as _cal
        import datetime as _dt
        from PyQt6.QtGui import QLinearGradient

        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        self._hit_events.clear()
        self._hit_slots.clear()

        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        bg_path = QPainterPath()
        bg_path.addRoundedRect(r, 16, 16)
        p.fillPath(bg_path, QColor(C["surface"]))
        p.setPen(QPen(QColor(C["line"]), 1.0))
        p.drawPath(bg_path)
        p.setClipPath(bg_path)

        today = _dt.date.today()
        now = _dt.datetime.now()
        grad_keys = ("sky", "violet", "amber", "rose", "emerald")

        if self._mode == "week":
            # Full 7-day Mon..Sun when wide; responsive 3-day window when narrow (<560px)
            if r.width() < 560:
                days = [self._anchor + _dt.timedelta(days=i) for i in range(3)]
            else:
                mon = self._anchor - _dt.timedelta(days=self._anchor.weekday())
                days = [mon + _dt.timedelta(days=i) for i in range(7)]
            time_w = 48.0 if r.width() < 560 else 56.0
            hdr_h = 52.0
            col_w = (r.width() - time_w) / float(len(days))
            start_h, end_h = 8, 20
            n_hours = end_h - start_h
            row_h = (r.height() - hdr_h) / float(n_hours)

            # Day headers + Today vertical highlight
            for i, d in enumerate(days):
                cx = r.left() + time_w + i * col_w
                is_today = (d == today)
                if is_today:
                    col_bg = QColor(C["accent"])
                    col_bg.setAlpha(18)
                    p.fillRect(QRectF(cx, r.top(), col_w, r.height()), col_bg)

                p.setPen(QPen(QColor(C["line"]), 1.0))
                p.drawLine(QPointF(cx, r.top() + hdr_h), QPointF(cx, r.bottom()))

                p.setFont(_px_font(UI_FONT, TYPE_SCALE["small"], QFont.Weight.DemiBold if is_today else QFont.Weight.Medium))
                p.setPen(QColor(C["accent"] if is_today else C["dim"]))
                p.drawText(QRectF(cx, r.top() + 8, col_w, 16), Qt.AlignmentFlag.AlignCenter, d.strftime("%a"))

                p.setFont(_px_font(UI_FONT, TYPE_SCALE["small"], QFont.Weight.Bold))
                if is_today:
                    pill = QRectF(cx + col_w / 2 - 22, r.top() + 26, 44, 20)
                    pp = QPainterPath()
                    pp.addRoundedRect(pill, 10, 10)
                    p.fillPath(pp, QColor(C["accent"]))
                    p.setPen(QColor(C["accent_ink"]))
                    p.drawText(pill, Qt.AlignmentFlag.AlignCenter, d.strftime("%-d %b"))
                else:
                    p.setPen(QColor(C["mute"]))
                    p.drawText(QRectF(cx, r.top() + 26, col_w, 20), Qt.AlignmentFlag.AlignCenter, d.strftime("%-d %b"))

            # Header bottom divider
            p.setPen(QPen(QColor(C["line"]), 1.0))
            p.drawLine(QPointF(r.left(), r.top() + hdr_h), QPointF(r.right(), r.top() + hdr_h))

            # Hour rows + clickable slots
            f_hr = _px_font(MONO_FONT, TYPE_SCALE["micro"], QFont.Weight.Normal)
            for h_idx in range(n_hours):
                hr = start_h + h_idx
                y = r.top() + hdr_h + h_idx * row_h
                p.setFont(f_hr)
                p.setPen(QColor(C["mute"]))
                p.drawText(QRectF(r.left() + 6, y - 7, time_w - 12, 16),
                           Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{hr:02d}:00")
                p.setPen(QPen(QColor(C["line"]), 1.0))
                p.drawLine(QPointF(r.left() + time_w, y), QPointF(r.right(), y))
                for di, d in enumerate(days):
                    cx = r.left() + time_w + di * col_w
                    self._hit_slots.append((QRectF(cx, y, col_w, row_h), _dt.datetime.combine(d, _dt.time(hr, 0))))

            # Current-time indicator line across week (Ref 1 style)
            if days[0] <= today <= days[-1]:
                now_hr = now.hour + now.minute / 60.0
                if start_h <= now_hr <= end_h:
                    ny = r.top() + hdr_h + (now_hr - start_h) * row_h
                    p.setPen(QPen(QColor(C["accent"]), 1.5))
                    p.drawLine(QPointF(r.left() + time_w, ny), QPointF(r.right(), ny))
                    dot_p = QPainterPath()
                    dot_p.addEllipse(QPointF(r.left() + time_w, ny), 4.0, 4.0)
                    p.fillPath(dot_p, QColor(C["accent"]))

            # Event blocks
            day_idx = {d: i for i, d in enumerate(days)}
            for ei, ev in enumerate(self._events):
                st_dt = _dt.datetime.fromtimestamp(ev["start"])
                if st_dt.date() not in day_idx:
                    continue
                di = day_idx[st_dt.date()]
                sh = 8.0 if ev.get("all_day") else (st_dt.hour + st_dt.minute / 60.0)
                dur_h = 1.0 if ev.get("all_day") else max(0.75, ((ev.get("end") or ev["start"] + 3600) - ev["start"]) / 3600.0)
                sh_clamped = max(float(start_h), min(float(end_h - 0.75), sh))
                eh_clamped = min(float(end_h), sh_clamped + dur_h)
                bx = r.left() + time_w + di * col_w + 4.0
                by = r.top() + hdr_h + (sh_clamped - start_h) * row_h + 2.0
                bw = col_w - 8.0
                bh = max(28.0, (eh_clamped - sh_clamped) * row_h - 4.0)
                br = QRectF(bx, by, bw, bh)
                bp = QPainterPath()
                bp.addRoundedRect(br, 10, 10)
                c1, c2 = CARD_GRADIENTS[grad_keys[ei % len(grad_keys)]]
                if ev.get("color"):   # alarms / reminders carry their kind's colour
                    c1, c2 = ev["color"], QColor(ev["color"]).darker(118).name()
                g = QLinearGradient(br.topLeft(), br.bottomRight())
                g.setColorAt(0.0, QColor(c1))
                g.setColorAt(1.0, QColor(c2))
                p.fillPath(bp, g)

                p.setFont(_px_font(UI_FONT, TYPE_SCALE["small"], QFont.Weight.Bold))
                p.setPen(QColor("#ffffff"))
                title_el = p.fontMetrics().elidedText(ev.get("title", "Event"), Qt.TextElideMode.ElideRight, int(bw - 12))
                p.drawText(QRectF(bx + 6, by + 4, bw - 12, 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, title_el)
                if bh >= 34:
                    p.setFont(_px_font(MONO_FONT, TYPE_SCALE["micro"], QFont.Weight.Normal))
                    p.setPen(QColor(255, 255, 255, 210))
                    t_str = "All day" if ev.get("all_day") else st_dt.strftime("%H:%M")
                    p.drawText(QRectF(bx + 6, by + 20, bw - 12, 14), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, t_str)
                self._hit_events.append((br, ev))
        else:
            # Month View (7x6 grid)
            cal = _cal.Calendar(firstweekday=0)
            weeks = cal.monthdatescalendar(self._anchor.year, self._anchor.month)
            while len(weeks) < 6:
                last = weeks[-1][-1]
                weeks.append([last + _dt.timedelta(days=k) for k in range(1, 8)])
            hdr_h = 34.0
            col_w = r.width() / 7.0
            row_h = (r.height() - hdr_h) / float(len(weeks))
            names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
            p.setFont(_px_font(UI_FONT, TYPE_SCALE["small"], QFont.Weight.DemiBold))
            for i, nm in enumerate(names):
                p.setPen(QColor(C["mute"]))
                p.drawText(QRectF(r.left() + i * col_w, r.top(), col_w, hdr_h), Qt.AlignmentFlag.AlignCenter, nm)
            p.setPen(QPen(QColor(C["line"]), 1.0))
            p.drawLine(QPointF(r.left(), r.top() + hdr_h), QPointF(r.right(), r.top() + hdr_h))

            ev_by_day: dict = {}
            for ev in self._events:
                ev_by_day.setdefault(_dt.datetime.fromtimestamp(ev["start"]).date(), []).append(ev)

            for ri, wk in enumerate(weeks):
                for ci, d in enumerate(wk):
                    cx = r.left() + ci * col_w
                    cy = r.top() + hdr_h + ri * row_h
                    cell = QRectF(cx, cy, col_w, row_h)
                    p.setPen(QPen(QColor(C["line"]), 1.0))
                    p.drawRect(cell)
                    self._hit_slots.append((cell, _dt.datetime.combine(d, _dt.time(10, 0))))

                    in_month = (d.month == self._anchor.month)
                    is_today = (d == today)
                    p.setFont(_px_font(UI_FONT, TYPE_SCALE["small"], QFont.Weight.Bold if is_today else QFont.Weight.Medium))
                    if is_today:
                        pill = QRectF(cx + 8, cy + 6, 24, 22)
                        pp = QPainterPath()
                        pp.addRoundedRect(pill, 11, 11)
                        p.fillPath(pp, QColor(C["accent"]))
                        p.setPen(QColor(C["accent_ink"]))
                        p.drawText(pill, Qt.AlignmentFlag.AlignCenter, str(d.day))
                    else:
                        p.setPen(QColor(C["text"] if in_month else C["mute"]))
                        p.drawText(QRectF(cx + 10, cy + 6, 28, 22), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, str(d.day))

                    # Up to 2 event pills per day cell
                    ey = cy + 30
                    for ei, ev in enumerate(ev_by_day.get(d, [])[:2]):
                        er = QRectF(cx + 6, ey, col_w - 12, 18)
                        ep = QPainterPath()
                        ep.addRoundedRect(er, 6, 6)
                        c1, _ = CARD_GRADIENTS[grad_keys[(ci + ei) % len(grad_keys)]]
                        p.fillPath(ep, QColor(ev.get("color") or c1))
                        p.setFont(_px_font(UI_FONT, TYPE_SCALE["caption"], QFont.Weight.DemiBold))
                        p.setPen(QColor("#ffffff"))
                        lbl = p.fontMetrics().elidedText(ev.get("title", "Event"), Qt.TextElideMode.ElideRight, int(er.width() - 8))
                        p.drawText(er.adjusted(4, 0, -4, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, lbl)
                        self._hit_events.append((er, ev))
                        ey += 21


class FlipBookWidget(QWidget):
    """Open-book reader: a two-page spread when wide enough (one page when narrow), a page-turn
    animation when the spread changes, and live sentence + word highlighting on the page being read."""
    page_turn_requested = pyqtSignal(int)  # -1 prev, +1 next

    TWO_UP_MIN = 820      # widget width at which a second page fits beside the first
    MIN_H = 460

    def __init__(self):
        super().__init__()
        from PyQt6.QtCore import QTimer
        self._title = "Open a book or document to begin reading"
        self._pages: list[str] = []
        self._cur = 0
        self._shown_start = -1
        self._sent_start = -1
        self._sent_end = -1
        self._word_spans: list[tuple[int, int]] = []
        self._word_idx = 0
        self._word_t0 = 0.0
        self._word_dur = 1.0

        self._flipping = False
        self._flip_dir = 1
        self._flip_prog = 0.0
        self._flip_two_up = False
        self._old_pm: QPixmap | None = None
        self._new_pm: QPixmap | None = None

        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(16)
        self._anim_timer.timeout.connect(self._step_anim)

        self._word_timer = QTimer(self)
        self._word_timer.setInterval(45)
        self._word_timer.timeout.connect(self._step_word)

        self.setMinimumHeight(self.MIN_H)

    # ---- book / spread model
    def two_up(self) -> bool:
        return self.width() >= self.TWO_UP_MIN

    def current_index(self) -> int:
        return self._cur

    def pages_per_view(self) -> int:
        return 2 if self.two_up() else 1

    def spread_start(self, idx: int | None = None) -> int:
        idx = self._cur if idx is None else idx
        return idx - (idx % 2) if self.two_up() else idx

    def visible_pages(self) -> list[int]:
        if not self._pages:
            return []
        s = self.spread_start()
        return [i for i in range(s, s + self.pages_per_view()) if i < len(self._pages)]

    def set_book(self, title: str, pages: list[str]):
        self._title = title
        self._pages = list(pages or [])
        self._cur = 0
        self._shown_start = -1
        self.clear_highlight()
        self._fit_height()

    def show_index(self, idx: int, flip_dir: int = 0):
        """Make page `idx` the active one. Animates only when the visible spread changes."""
        if not self._pages:
            return
        idx = max(0, min(len(self._pages) - 1, idx))
        new_start = self.spread_start(idx)
        animate = (flip_dir != 0 and self._shown_start >= 0 and new_start != self._shown_start
                   and self.width() > 40 and self.height() > 40)
        old_pm = self._render_pixmap() if animate else None
        self._cur = idx
        self._shown_start = new_start
        self._sent_start = self._sent_end = -1
        self._word_spans = []
        self._word_idx = 0
        self._word_timer.stop()
        if animate and old_pm is not None and old_pm.size() == self.size():
            self._old_pm = old_pm
            self._new_pm = self._render_pixmap()
            self._flip_dir = 1 if flip_dir > 0 else -1
            self._flip_two_up = self.two_up()
            self._flip_prog = 0.0
            self._flipping = True
            self._anim_timer.start()
        else:
            self._flipping = False
            self._old_pm = self._new_pm = None
        self._fit_height()   # deferred to the end of the turn while flipping
        self.update()

    # ---- highlighting (offsets are into the active page's text)
    def highlight_sentence(self, start: int, end: int, est_sec: float):
        import re as _re
        import time as _time
        self._sent_start = start
        self._sent_end = end
        text = self._pages[self._cur] if self._pages else ""
        seg = text[max(0, start):max(0, end)]
        self._word_spans = [(start + m.start(), start + m.end()) for m in _re.finditer(r"\S+", seg)]
        self._word_idx = 0
        self._word_t0 = _time.monotonic()
        self._word_dur = max(0.5, float(est_sec))
        if self._word_spans:
            self._word_timer.start()
        self.update()

    def clear_highlight(self):
        self._word_timer.stop()
        self._sent_start = -1
        self._sent_end = -1
        self._word_spans = []
        self.update()

    def _step_word(self):
        import time as _time
        if not self._word_spans:
            self._word_timer.stop()
            return
        elapsed = _time.monotonic() - self._word_t0
        frac = max(0.0, min(0.999, elapsed / self._word_dur))
        idx = min(len(self._word_spans) - 1, int(frac * len(self._word_spans)))
        if idx != self._word_idx:
            self._word_idx = idx
            self.update()

    def _step_anim(self):
        self._flip_prog += 0.055
        if self._flip_prog >= 1.0:
            self._flip_prog = 1.0
            self._flipping = False
            self._anim_timer.stop()
            self._old_pm = None
            self._new_pm = None
            self._fit_height()
        self.update()

    # ---- geometry
    def _book_rect(self) -> QRectF:
        return QRectF(self.rect()).adjusted(2, 2, -6, -6)

    def _page_rects(self, r: QRectF) -> list[QRectF]:
        """Content rects (text column incl. header/footer band) for each visible page slot."""
        if self.two_up():
            mid = r.center().x()
            return [QRectF(r.left() + 36, r.top(), mid - 28 - (r.left() + 36), r.height()),
                    QRectF(mid + 28, r.top(), r.right() - 36 - (mid + 28), r.height())]
        return [QRectF(r.left() + 36, r.top(), r.width() - 72, r.height())]

    def _make_doc(self, text: str, width: float):
        from PyQt6.QtGui import QTextDocument
        doc = QTextDocument()
        doc.setDocumentMargin(0)
        doc.setDefaultFont(_px_font(UI_FONT, 15, QFont.Weight.Normal))
        doc.setPlainText(text)
        doc.setTextWidth(max(120.0, width))
        return doc

    def _fit_height(self):
        """Grow to fit the tallest visible page so text is never clipped. Frozen during a page
        turn: the turn is drawn from snapshots taken at the current size."""
        if self._flipping:
            return
        need = self.MIN_H
        if self._pages and self.width() > 40:
            rects = self._page_rects(self._book_rect())
            for slot, i in enumerate(self.visible_pages()):
                h = self._make_doc(self._pages[i], rects[slot].width()).size().height()
                need = max(need, int(h) + 58 + 52)
        if self.minimumHeight() != need:
            self.setMinimumHeight(need)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self._flipping and self._old_pm is not None and self._old_pm.size() != self.size():
            self._anim_timer.stop()          # snapshots no longer fit: finish the turn instantly
            self._flipping = False
            self._old_pm = self._new_pm = None
        if self._pages:
            self._shown_start = self.spread_start()
        self._fit_height()

    # ---- painting
    def _render_pixmap(self) -> QPixmap:
        pm = QPixmap(self.size())
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        self._paint_book(p)
        p.end()
        return pm

    def _palette(self):
        is_light = (CURRENT_THEME == "white")
        return dict(
            light=is_light,
            paper=QColor("#fcfaf4" if is_light else "#121724"),
            edge=QColor("#e5dfd2" if is_light else "#232c42"),
            ink=QColor("#1f2937" if is_light else "#e5e7eb"),
            mute=QColor("#78716c" if is_light else "#64748b"),
        )

    def _paint_book(self, p: QPainter):
        from PyQt6.QtGui import QLinearGradient
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pal = self._palette()
        r = self._book_rect()
        two = self.two_up() and bool(self._pages)

        # stacked-pages shadow, then the paper
        bp = QPainterPath()
        bp.addRoundedRect(r.adjusted(4, 4, 4, 4), 16, 16)
        p.fillPath(bp, QColor(0, 0, 0, 22 if pal["light"] else 70))
        pg = QPainterPath()
        pg.addRoundedRect(r, 16, 16)
        p.fillPath(pg, pal["paper"])
        p.setPen(QPen(pal["edge"], 1.2))
        p.drawPath(pg)

        p.save()
        p.setClipPath(pg)
        a = 26 if pal["light"] else 70
        if two:
            # centre gutter: shade falls into the spine from both pages
            mid = r.center().x()
            g = QLinearGradient(mid - 40, 0, mid + 40, 0)
            g.setColorAt(0.0, QColor(0, 0, 0, 0))
            g.setColorAt(0.47, QColor(0, 0, 0, a))
            g.setColorAt(0.5, QColor(0, 0, 0, int(a * 1.6)))
            g.setColorAt(0.53, QColor(0, 0, 0, a))
            g.setColorAt(1.0, QColor(0, 0, 0, 0))
            p.fillRect(QRectF(mid - 40, r.top(), 80, r.height()), g)
        else:
            g = QLinearGradient(r.left(), 0, r.left() + 26, 0)
            g.setColorAt(0.0, QColor(0, 0, 0, int(a * 0.85)))
            g.setColorAt(1.0, QColor(0, 0, 0, 0))
            p.fillRect(QRectF(r.left(), r.top(), 26, r.height()), g)
        p.restore()

        if not self._pages:
            p.setFont(_px_font(UI_FONT, TYPE_SCALE["heading"], QFont.Weight.Medium))
            p.setPen(pal["mute"])
            p.drawText(r.adjusted(40, 60, -40, -40), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                       "Press “Open a book” above or say “Delilah, read <book name>”.")
            return

        rects = self._page_rects(r)
        vis = self.visible_pages()
        total = len(self._pages)
        for slot, i in enumerate(vis):
            cr = rects[slot]
            # header: title on the left page, page range on the right (single page: both)
            p.setFont(_px_font(UI_FONT, TYPE_SCALE["small"], QFont.Weight.DemiBold))
            p.setPen(pal["mute"])
            if slot == 0:
                p.drawText(QRectF(cr.left(), cr.top() + 16, cr.width() - (0 if two else 120), 20),
                           Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                           p.fontMetrics().elidedText(self._title, Qt.TextElideMode.ElideRight,
                                                      int(cr.width() - (0 if two else 120))))
            if slot == len(vis) - 1:
                label = (f"Pages {vis[0] + 1}–{vis[-1] + 1} of {total}" if len(vis) > 1
                         else f"Page {i + 1} of {total}")
                p.setFont(_px_font(MONO_FONT, TYPE_SCALE["caption"], QFont.Weight.Medium))
                p.drawText(QRectF(cr.right() - 200, cr.top() + 16, 200, 20),
                           Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, label)
            p.setPen(QPen(pal["edge"], 1.0))
            p.drawLine(QPointF(cr.left(), cr.top() + 42), QPointF(cr.right(), cr.top() + 42))

            # footer: folio, on the outer corner of each page
            p.setFont(_px_font(MONO_FONT, TYPE_SCALE["caption"], QFont.Weight.Medium))
            p.setPen(pal["mute"])
            outer = Qt.AlignmentFlag.AlignLeft if (two and slot == 0) else Qt.AlignmentFlag.AlignRight
            p.drawText(QRectF(cr.left(), cr.bottom() - 36, cr.width(), 20),
                       outer | Qt.AlignmentFlag.AlignVCenter, str(i + 1))

            self._paint_text(p, self._pages[i], cr, active=(i == self._cur), ink=pal["ink"])

    def _paint_text(self, p: QPainter, text: str, cr: QRectF, active: bool, ink: QColor):
        from PyQt6.QtGui import QTextCharFormat, QTextCursor
        doc = self._make_doc(text, cr.width())
        cur = QTextCursor(doc)
        cur.select(QTextCursor.SelectionType.Document)
        base = QTextCharFormat()
        base.setForeground(ink)
        cur.setCharFormat(base)
        if active and 0 <= self._sent_start < self._sent_end <= len(text):
            cur.setPosition(self._sent_start)
            cur.setPosition(self._sent_end, QTextCursor.MoveMode.KeepAnchor)
            f = QTextCharFormat()
            bg = QColor(C["accent"])
            bg.setAlpha(45)
            f.setBackground(bg)
            cur.mergeCharFormat(f)
        if active and self._word_spans and 0 <= self._word_idx < len(self._word_spans):
            ws, we = self._word_spans[self._word_idx]
            if 0 <= ws < we <= len(text):
                cur.setPosition(ws)
                cur.setPosition(we, QTextCursor.MoveMode.KeepAnchor)
                f = QTextCharFormat()
                f.setBackground(QColor(C["accent"]))
                f.setForeground(QColor(C["accent_ink"]))
                f.setFontWeight(QFont.Weight.Bold)
                cur.mergeCharFormat(f)
        p.save()
        p.translate(cr.left(), cr.top() + 58)
        doc.drawContents(p, QRectF(0, 0, cr.width(), cr.height() - 58 - 44))
        p.restore()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self._flipping or self._old_pm is None or self._new_pm is None:
            self._paint_book(p)
            return
        t = 1.0 - (1.0 - self._flip_prog) ** 3   # ease-out cubic
        if self._flip_two_up:
            self._paint_spread_turn(p, t)
        else:
            self._paint_sweep(p, t)

    def _paint_spread_turn(self, p: QPainter, t: float):
        """Book turn: the page lifts off one side, folds over the spine and lands on the other."""
        from PyQt6.QtGui import QLinearGradient
        W, H = float(self.width()), float(self.height())
        mid = self._book_rect().center().x()
        old, new = self._old_pm, self._new_pm
        fwd = self._flip_dir > 0
        # what lies still: forward keeps the old left page and reveals the new right page under it
        still_l, still_r = (old, new) if fwd else (new, old)
        p.drawPixmap(QRectF(0, 0, mid, H), still_l, QRectF(0, 0, mid, H))
        p.drawPixmap(QRectF(mid, 0, W - mid, H), still_r, QRectF(mid, 0, W - mid, H))

        # the turning leaf: first half shrinks into the spine from its side, second half grows out the other
        if t < 0.5:
            k = 1.0 - t * 2.0
            src_pm, on_right = (old, True) if fwd else (old, False)
        else:
            k = (t - 0.5) * 2.0
            src_pm, on_right = (new, False) if fwd else (new, True)
        half_src = QRectF(mid, 0, W - mid, H) if on_right else QRectF(0, 0, mid, H)
        w = max(1.0, half_src.width() * k)
        dst = QRectF(mid, 0, w, H) if on_right else QRectF(mid - w, 0, w, H)
        paper = QPainterPath()
        paper.addRoundedRect(self._book_rect(), 16, 16)
        p.save()
        p.setClipPath(paper)
        p.drawPixmap(dst, src_pm, half_src)
        # the leaf curves away from the spine: darkest at the hinge, fading toward its free edge,
        # and darker overall the more upright it stands (k small)
        lift = 1.0 - k
        hinge, free = (dst.left(), dst.right()) if on_right else (dst.right(), dst.left())
        lg = QLinearGradient(hinge, 0, free, 0)
        lg.setColorAt(0.0, QColor(0, 0, 0, int(20 + 70 * lift)))
        lg.setColorAt(0.6, QColor(0, 0, 0, int(35 * lift)))
        lg.setColorAt(1.0, QColor(255, 255, 255, int(60 * lift)))
        p.fillRect(dst, lg)
        edge_x = dst.right() if on_right else dst.left()
        cw = 30.0 * (1.0 - k) + 6
        g = QLinearGradient(edge_x, 0, edge_x + (cw if on_right else -cw), 0)
        g.setColorAt(0.0, QColor(0, 0, 0, int(70 * (1.0 - k)) + 10))
        g.setColorAt(1.0, QColor(0, 0, 0, 0))
        cast = QRectF(edge_x, 0, cw, H) if on_right else QRectF(edge_x - cw, 0, cw, H)
        p.fillRect(cast, g)
        p.restore()

    def _paint_sweep(self, p: QPainter, t: float):
        from PyQt6.QtGui import QLinearGradient
        r = QRectF(self.rect())
        if self._flip_dir > 0:
            p.drawPixmap(0, 0, self._new_pm)
            fold_w = max(2.0, r.width() * (1.0 - t))
            p.drawPixmap(QRectF(0, 0, fold_w, r.height()), self._old_pm, QRectF(0, 0, fold_w, r.height()))
        else:
            p.drawPixmap(0, 0, self._old_pm)
            fold_w = max(2.0, r.width() * t)
            p.drawPixmap(QRectF(0, 0, fold_w, r.height()), self._new_pm, QRectF(0, 0, fold_w, r.height()))
        sh = QLinearGradient(fold_w, 0, min(r.width(), fold_w + 34), 0)
        sh.setColorAt(0.0, QColor(0, 0, 0, int(90 * (1.0 - t))))
        sh.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.fillRect(QRectF(fold_w, 2, 34, r.height() - 4), sh)
        p.setPen(QPen(QColor(255, 255, 255, 110), 1.5))
        p.drawLine(QPointF(fold_w, 4), QPointF(fold_w, r.height() - 4))
