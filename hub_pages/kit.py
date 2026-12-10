"""The Hub's page design language, shared by the pages: a row of stat tiles, titled cards, and one painted list.

    tiles  = kit.tile_row(kit.StatTile("Sources", "folder"), ...)      # headline figures
    box, body, note = kit.panel("Sources", some_button)                # a titled card
    lst = kit.ItemList(); lst.set_rows([{...}])                        # rows inside a card

Everything takes its colours from the theme at paint time, so a theme change needs no rebuild.
"""
from PyQt6.QtCore import QEvent, QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QToolTip, QVBoxLayout, QWidget

import ui_kit as ui
from ui_kit import C, text

AVATAR_COLORS = ("#6d5efc", "#0ea5e9", "#10b981", "#f59e0b", "#ec4899", "#14b8a6", "#8b5cf6", "#f97316")


def qc(v: str) -> QColor:
    """A theme colour as a QColor; themes use both '#rrggbb' and 'rgba(r,g,b,a)'."""
    v = str(v).strip()
    if v.startswith("rgb"):
        n = [float(x) for x in v[v.index("(") + 1:v.rindex(")")].split(",")]
        c = QColor(int(n[0]), int(n[1]), int(n[2]))
        if len(n) > 3:
            c.setAlphaF(n[3] if n[3] <= 1 else n[3] / 255)
        return c
    return QColor(v)


def _color(key: str) -> str:
    """A theme token name ('accent', 'good', 'warn', 'bad', 'info'…) or a literal colour."""
    return C.get(key, key) if key else C["dim"]


def _f(w: QWidget, px: float, weight=QFont.Weight.Normal) -> QFont:
    f = QFont(w.font())
    f.setPixelSize(int(px))
    f.setWeight(weight)
    return f


class StatTile(QFrame):
    """One headline figure: a tinted icon and label, the value, and a line of context."""

    def __init__(self, label: str, icon: str, color: str = "accent"):
        super().__init__()
        self.setObjectName("panel")
        self.color, self.icon_name = color, icon
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 14, 16, 14)
        v.setSpacing(4)
        h = QHBoxLayout()
        h.setSpacing(8)
        self.ico = QLabel()
        self.ico.setFixedSize(26, 26)
        self.ico.setAlignment(Qt.AlignmentFlag.AlignCenter)
        h.addWidget(self.ico)
        h.addWidget(text(label, "micro"), 1)
        v.addLayout(h)
        v.addSpacing(4)
        self.value = ui.Elided("—", "title")
        v.addWidget(self.value)
        self.sub = ui.Elided("", "faint")
        v.addWidget(self.sub)
        self.set("—")

    def set(self, value: str, sub: str = "", value_color: str = "", sub_color: str = "", tip: str = ""):
        ic = _color(self.color)
        self.ico.setPixmap(ui.icon(self.icon_name, ic, 15).pixmap(15, 15))
        self.ico.setStyleSheet(f"background: {ui.rgba(ic, 0.14)}; border-radius: 13px;")
        self.value.setStyleSheet("font-size: 20px; font-weight: 600; letter-spacing: -0.3px;"
                                 + (f"color: {_color(value_color)};" if value_color else ""))
        self.value.setText(value)
        self.sub.setStyleSheet(f"color: {_color(sub_color)};" if sub_color else "")
        self.sub.setText(sub)
        self.setToolTip(tip)


def tile_row(*tiles: StatTile, min_col: int = 190) -> ui.FlowGrid:
    g = ui.FlowGrid(min_col=min_col, spacing=10, even=False)
    for t in tiles:
        g.add(t)
    return g


def panel(title: str, *right, grow: bool = False) -> tuple[QFrame, QVBoxLayout, QLabel]:
    """A titled card: (frame, body layout, the faint note beside the title). Widgets in `right` sit at the
    right of the heading. grow=True lets the card take spare height (an editor or a log)."""
    box = QFrame()
    box.setObjectName("panel")
    box.setSizePolicy(QSizePolicy.Policy.Preferred,
                      QSizePolicy.Policy.Expanding if grow else QSizePolicy.Policy.Maximum)
    v = QVBoxLayout(box)
    v.setContentsMargins(18, 14, 18, 16)
    v.setSpacing(10)
    h = QHBoxLayout()
    h.setSpacing(8)
    h.addWidget(text(title, "heading"))
    note = text("", "faint")
    h.addWidget(note)
    h.addStretch()
    for w in right:
        h.addWidget(w)
    v.addLayout(h)
    return box, v, note


class ItemList(QWidget):
    """A list painted as one widget, for inside a card. Each row is a dict:

        title, sub          the two lines of text
        icon, color         an icon in a tinted circle (color: theme token or literal)   — or —
        initials            two letters in a coloured circle (people)
        right               a string or list of strings, right-aligned in columns
        check               True: the leading circle is a tick box (emits action("check", data)); "done": ticked
        sub_color           colour of the second line (a warning, say)
        pill                (text, color): a small status pill before the right-hand columns
        actions             [(icon, tooltip, key)]: shown at the right while the row is hovered
        tip, data

    Clicking a row emits clicked(data); clicking an action emits action(key, data)."""
    clicked = pyqtSignal(object)
    action = pyqtSignal(str, object)
    ROW, BTN = 58, 32

    def __init__(self, col_w: int = 118, clickable: bool = True):
        super().__init__()
        self.rows: list[dict] = []
        self.col_w, self.clickable = col_w, clickable
        self._hover, self._hover_act = -1, -1
        self.setMouseTracking(True)

    def set_rows(self, rows: list[dict]):
        self.rows, self._hover, self._hover_act = rows, -1, -1
        self.setFixedHeight(len(rows) * self.ROW)
        self.setVisible(bool(rows))
        self.update()

    # ---- geometry
    def _row_at(self, y: float) -> int:
        i = int(y // self.ROW)
        return i if 0 <= i < len(self.rows) else -1

    def _act_rects(self, i: int) -> list[QRectF]:
        acts = self.rows[i].get("actions") or []
        y = i * self.ROW + (self.ROW - self.BTN) / 2
        x = self.width() - 8 - len(acts) * (self.BTN + 4) + 4
        return [QRectF(x + k * (self.BTN + 4), y, self.BTN, self.BTN) for k in range(len(acts))]

    def _on_check(self, i: int, pos) -> bool:
        return i >= 0 and bool(self.rows[i].get("check")) and pos.x() < 48

    def _safe_right(self, i: int) -> float:
        r = self.rows[i]
        w = float(self.width())
        acts = r.get("actions") or []
        acts_left = (w - 8 - len(acts) * (self.BTN + 4) + 4 - 10) if acts else (w - 12.0)
        unhov = w - 12.0
        cols = r.get("right") or []
        cols = [cols] if isinstance(cols, str) else list(cols)
        if w < 560:
            cols = cols[-1:]
        f_right = _f(self, 13)
        for k, s in enumerate(reversed(cols)):
            cw = max(self.col_w, QFontMetrics(f_right).horizontalAdvance(s) + 16) if k == 0 else self.col_w
            unhov -= cw
        if r.get("pill") and w >= 440:
            f_pill = _f(self, 11.5, QFont.Weight.DemiBold)
            pw = QFontMetrics(f_pill).horizontalAdvance(r["pill"][0]) + 30
            unhov -= pw + (10 if cols else 0)
        return min(acts_left, unhov)

    def _link_rect(self, i: int) -> QRectF | None:
        if i < 0 or i >= len(self.rows):
            return None
        r = self.rows[i]
        lc = r.get("link_chip")
        if not lc or self.width() < 340:
            return None
        label = lc[0]
        f_title = _f(self, 14, QFont.Weight.Medium)
        f_chip = _f(self, 11.5, QFont.Weight.DemiBold)
        cw = min(156.0, float(QFontMetrics(f_chip).horizontalAdvance(label) + 32))
        tx = 54.0
        safe_r = self._safe_right(i)
        max_tw = max(44.0, safe_r - tx - cw - 14.0)
        nat_tw = float(QFontMetrics(f_title).horizontalAdvance(r.get("title", "")))
        drawn_tw = min(nat_tw, max_tw)
        y = i * self.ROW
        cy = (y + 8.0) if r.get("sub") else (y + (self.ROW - 22.0) / 2.0)
        return QRectF(tx + drawn_tw + 8.0, cy, cw, 22.0)

    def _on_link(self, i: int, pos) -> bool:
        lr = self._link_rect(i)
        return lr is not None and lr.adjusted(-2, -2, 2, 2).contains(pos)

    def _act_at(self, i: int, pos) -> int:
        if i < 0:
            return -1
        return next((k for k, r in enumerate(self._act_rects(i)) if r.contains(pos)), -1)

    # ---- mouse
    def mouseMoveEvent(self, e):
        i = self._row_at(e.position().y())
        a = self._act_at(i, e.position())
        if a < 0 and self._on_link(i, e.position()):
            a = -3
        elif a < 0 and self._on_check(i, e.position()):
            a = -2
        if (i, a) != (self._hover, self._hover_act):
            self._hover, self._hover_act = i, a
            hand = i >= 0 and (a != -1 or self.clickable)
            self.setCursor(Qt.CursorShape.PointingHandCursor if hand else Qt.CursorShape.ArrowCursor)
            self.update()

    def leaveEvent(self, e):
        self._hover, self._hover_act = -1, -1
        self.update()

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton:
            return
        i = self._row_at(e.position().y())
        if i < 0:
            return
        a = self._act_at(i, e.position())
        if a >= 0:
            self.action.emit(self.rows[i]["actions"][a][2], self.rows[i].get("data"))
        elif self._on_link(i, e.position()):
            self.action.emit("link", self.rows[i].get("data"))
        elif self._on_check(i, e.position()):
            self.action.emit("check", self.rows[i].get("data"))
        elif self.clickable:
            self.clicked.emit(self.rows[i].get("data"))

    def event(self, e):
        if e.type() == QEvent.Type.ToolTip:
            i = self._row_at(e.pos().y())
            pt = QPointF(e.pos())
            a = self._act_at(i, pt)
            tip = ("" if i < 0 else self.rows[i]["actions"][a][1] if a >= 0 else
                   (self.rows[i]["link_chip"][1] if self._on_link(i, pt) else
                    ("Mark as not done" if self.rows[i]["check"] == "done" else "Mark done")
                    if self._on_check(i, pt) else self.rows[i].get("tip", "")))
            QToolTip.showText(e.globalPos(), tip, self)
            return True
        return super().event(e)

    # ---- paint
    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w = self.width()
        f_title, f_sub = _f(self, 14, QFont.Weight.Medium), _f(self, 12.5)
        f_right, f_pill = _f(self, 13), _f(self, 11.5, QFont.Weight.DemiBold)
        first = max(0, ev.rect().top() // self.ROW)
        last = min(len(self.rows) - 1, ev.rect().bottom() // self.ROW)
        for i in range(first, last + 1):
            r = self.rows[i]
            y = i * self.ROW
            hovered = i == self._hover
            if hovered:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(qc(C["hover"]))
                p.drawRoundedRect(QRectF(0, y + 2, w, self.ROW - 4), 12, 12)
            elif i < len(self.rows) - 1:
                p.setPen(QPen(qc(C["line"]), 1))
                p.drawLine(QPointF(8, y + self.ROW - 0.5), QPointF(w - 8, y + self.ROW - 0.5))
            # leading circle
            circle = QRectF(8, y + (self.ROW - 34) / 2, 34, 34)
            p.setPen(Qt.PenStyle.NoPen)
            if r.get("initials"):
                col = QColor(AVATAR_COLORS[sum(map(ord, r["initials"] + r.get("title", ""))) % len(AVATAR_COLORS)])
                tint = QColor(col)
                tint.setAlphaF(0.16)
                p.setBrush(tint)
                p.drawEllipse(circle)
                p.setPen(col)
                p.setFont(_f(self, 12.5, QFont.Weight.Bold))
                p.drawText(circle, Qt.AlignmentFlag.AlignCenter, r["initials"])
            elif r.get("check"):
                col = QColor(_color(r.get("color", "")))
                ring = circle.adjusted(6, 6, -6, -6)
                done, hot = r["check"] == "done", hovered and self._hover_act == -2
                p.setPen(QPen(col, 1.8))
                p.setBrush(col if done else qc(ui.rgba(col.name(), 0.16)) if hot else Qt.BrushStyle.NoBrush)
                p.drawEllipse(ring)
                if done or hot:
                    p.drawPixmap(int(ring.left() + 4), int(ring.top() + 4),
                                 ui.icon("check", "#ffffff" if done else col.name(), 14).pixmap(14, 14))
            else:
                col = QColor(_color(r.get("color", "")))
                tint = QColor(col)
                tint.setAlphaF(0.14)
                p.setBrush(tint)
                p.drawEllipse(circle)
                p.drawPixmap(int(circle.left() + 9), int(circle.top() + 9),
                             ui.icon(r.get("icon", "file"), col.name(), 16).pixmap(16, 16))
            # right side: actions while hovered, otherwise the columns (+ pill)
            acts = r.get("actions") or []
            right_edge = w - 12.0
            if hovered and acts:
                for k, rect in enumerate(self._act_rects(i)):
                    hot = k == self._hover_act
                    danger = acts[k][0] == "trash"
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(qc(ui.rgba(C["bad"], 0.14) if hot and danger else C["line"] if hot else C["card"]))
                    p.drawEllipse(rect)
                    ic = C["bad"] if hot and danger else C["text"] if hot else C["dim"]
                    p.drawPixmap(int(rect.left() + 8), int(rect.top() + 8), ui.icon(acts[k][0], ic, 16).pixmap(16, 16))
                right_edge = self._act_rects(i)[0].left() - 10
            else:
                cols = r.get("right") or []
                cols = [cols] if isinstance(cols, str) else list(cols)
                if w < 560:
                    cols = cols[-1:]
                p.setFont(f_right)
                for k, s in enumerate(reversed(cols)):
                    p.setPen(qc(C["dim"] if k == 0 else C["mute"]))
                    cw = max(self.col_w, QFontMetrics(f_right).horizontalAdvance(s) + 16) if k == 0 else self.col_w
                    p.drawText(QRectF(right_edge - cw, y, cw, self.ROW),
                               Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, s)
                    right_edge -= cw
                if r.get("pill") and w >= 440:
                    label, pc = r["pill"]
                    col = QColor(_color(pc))
                    pw = QFontMetrics(f_pill).horizontalAdvance(label) + 30
                    pill = QRectF(right_edge - pw - (10 if cols else 0), y + (self.ROW - 24) / 2, pw, 24)
                    tint = QColor(col)
                    tint.setAlphaF(0.13)
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(tint)
                    p.drawRoundedRect(pill, 12, 12)
                    p.setBrush(col)
                    p.drawEllipse(QRectF(pill.left() + 10, pill.center().y() - 3, 6, 6))
                    p.setFont(f_pill)
                    p.setPen(qc(C["text"]))
                    p.drawText(QRectF(pill.left() + 22, pill.top(), pw - 22, 24),
                               Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)
                    right_edge = pill.left()
            # title + inline clickable link_chip + sub
            tx = 54.0
            sub = r.get("sub", "")
            lr = self._link_rect(i)
            title_tw = max(40.0, (lr.left() - tx - 8.0) if lr is not None else (right_edge - tx - 12.0))
            p.setFont(f_title)
            p.setPen(qc(C["text"]))
            title_rect = QRectF(tx, y + 9, title_tw, 20) if sub else QRectF(tx, y, title_tw, self.ROW)
            p.drawText(title_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                       QFontMetrics(f_title).elidedText(r.get("title", ""), Qt.TextElideMode.ElideRight, int(title_tw)))
            if lr is not None:
                lbl_c, _tip_c, ico_c = r["link_chip"]
                hot_l = hovered and self._hover_act == -3
                acc = QColor(_color("accent"))
                fill = QColor(acc)
                fill.setAlphaF(0.24 if hot_l else 0.13)
                edge = QColor(acc)
                edge.setAlphaF(0.65 if hot_l else 0.30)
                p.setPen(QPen(edge, 1.0))
                p.setBrush(fill)
                p.drawRoundedRect(lr, 11, 11)
                ic_hex = acc.name()
                p.drawPixmap(int(lr.left() + 8), int(lr.center().y() - 6), ui.icon(ico_c, ic_hex, 13).pixmap(13, 13))
                p.setFont(f_pill)
                p.setPen(acc if not hot_l else qc(C["text"]))
                tw_c = max(10, int(lr.width() - 28))
                p.drawText(QRectF(lr.left() + 24, lr.top(), tw_c, lr.height()),
                           Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                           QFontMetrics(f_pill).elidedText(lbl_c, Qt.TextElideMode.ElideRight, tw_c))
            if sub:
                sub_tw = max(40.0, right_edge - tx - 12.0)
                p.setFont(f_sub)
                p.setPen(qc(_color(r["sub_color"]) if r.get("sub_color") else C["mute"]))
                p.drawText(QRectF(tx, y + 29, sub_tw, 20), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                           QFontMetrics(f_sub).elidedText(sub, Qt.TextElideMode.ElideRight, int(sub_tw)))
