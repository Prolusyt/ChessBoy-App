"""Small always-on-top, click-through windows that draw one evaluation bar each,
and optionally an arrow for the engine's best move on the board.

Each bar gets its own window placed beside its board, and each arrow a window
just as big as the arrow, so nothing covers the rest of the screen (which keeps
working even without a compositor on Linux).
"""

from __future__ import annotations

import math
import os
import sys
from dataclasses import dataclass

from . import chesscore as chess
from PySide6.QtCore import QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import (QColor, QFont, QFontMetrics, QGuiApplication, QPainter, QPainterPath, QPen, QPolygonF,
                           QRegion)
from PySide6.QtWidgets import QApplication, QWidget

from .config import DEFAULT_COLORS
from .engine import Evaluation

WHITE = QColor(240, 240, 240)
BLACK = QColor(64, 61, 57)
UNKNOWN = QColor(150, 150, 150)
FRAME = QColor(0, 0, 0, 140)
MIDLINE = QColor(230, 90, 60)


def palette(colors: dict[str, str]) -> dict[str, QColor]:
    """The colours of the arrows and rings; one that can't be understood is the original one."""
    out = {}
    for name, original in DEFAULT_COLORS.items():
        color = QColor(colors.get(name, original))
        out[name] = color if color.isValid() else QColor(original)
    return out


@dataclass
class BarState:
    x: float            # board geometry in logical screen coordinates
    y: float
    size: float
    flipped: bool
    fen: str | None
    turn_known: bool
    evaluation: Evaluation | None = None
    best_move: str | None = None   # UCI move to draw as an arrow, None for no arrow
    second_move: str | None = None   # a red arrow: the second-best move
    threat_move: str | None = None   # learn mode: an orange arrow (the opponent's threat or move)
    rings: tuple[tuple[int, bool], ...] = ()   # learn mode: (square, is it your piece)
    hint: int | None = None        # square of the piece to move, when only that is to be shown
    caption: str = ""              # written above the board (the opening)

    def has_marks(self) -> bool:
        return bool(self.best_move or self.second_move or self.threat_move or self.rings
                    or self.hint is not None)


def exclude_from_capture(widget: QWidget, on: bool = True) -> bool:
    """Keep our bars out of screenshots so they never confuse detection (Windows 10 2004+).

    A screenshot then shows what is behind the window. Returns whether that works here.
    """
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        WDA_EXCLUDEFROMCAPTURE = 0x11
        return bool(ctypes.windll.user32.SetWindowDisplayAffinity(
            int(widget.winId()), WDA_EXCLUDEFROMCAPTURE if on else 0))
    except Exception:  # noqa: BLE001 - older Windows: bars may be captured, which is harmless
        return False


def is_in_front(widget: QWidget) -> bool:
    """Is nothing of another program covering the middle of ``widget``?"""
    center = widget.rect().center()
    if QGuiApplication.platformName() != "windows":
        return QApplication.topLevelAt(widget.mapToGlobal(center)) is not None
    # Qt would also find our own arrows, which lie over the windows of other programs too.
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32")
    user32.WindowFromPoint.argtypes, user32.WindowFromPoint.restype = [wintypes.POINT], wintypes.HWND
    top = widget.window()
    ratio = top.devicePixelRatioF()
    at = widget.mapTo(top, center)
    point = wintypes.POINT(round(at.x() * ratio), round(at.y() * ratio))
    user32.ClientToScreen(wintypes.HWND(int(top.winId())), ctypes.byref(point))
    owner = wintypes.DWORD()
    user32.GetWindowThreadProcessId(wintypes.HWND(user32.WindowFromPoint(point)), ctypes.byref(owner))
    return owner.value == os.getpid()


class BarWindow(QWidget):
    def __init__(self, bar_width: int, show_numbers: bool, screen_left: float):
        super().__init__(None)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                            | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus
                            | Qt.NoDropShadowWindowHint | Qt.X11BypassWindowManagerHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.bar_width = bar_width
        self.show_numbers = show_numbers
        self.screen_left = screen_left
        self.state: BarState | None = None
        self.shown = 0.5          # animated white share
        self._anim = QTimer(self)
        self._anim.timeout.connect(self._step)
        self._anim.start(33)

    def showEvent(self, event):  # noqa: N802 - Qt naming
        super().showEvent(event)
        exclude_from_capture(self)

    def set_state(self, state: BarState) -> None:
        first = self.state is None
        self.state = state
        if first and state.evaluation is not None:
            self.shown = state.evaluation.white_share()
        width = self.bar_width or max(10, min(26, round(state.size / 24)))
        gap = max(2, round(width * 0.25))
        x = state.x - gap - width
        if x < self.screen_left:  # no room on the left: put it on the right
            x = state.x + state.size + gap
        geo = QRect(round(x), round(state.y), width, round(state.size))
        if geo != self.geometry():
            self.setGeometry(geo)
        self.update()

    def _step(self) -> None:
        ev = self.state.evaluation if self.state else None
        target = ev.white_share() if ev else 0.5
        if abs(target - self.shown) > 0.002:
            self.shown += (target - self.shown) * 0.25
            self.update()

    def paintEvent(self, event):  # noqa: N802
        if self.state is None:
            return
        p = QPainter(self)
        w, h = self.width(), self.height()
        rect = QRectF(0, 0, w, h)
        st = self.state
        if st.fen is None:
            p.fillRect(rect, UNKNOWN)
            self._text(p, w, h, "?", top=True, color=QColor(30, 30, 30))
            p.end()
            return
        white_h = h * self.shown
        p.fillRect(rect, BLACK)
        if st.flipped:  # black at the bottom: white fills from the top
            p.fillRect(QRectF(0, 0, w, white_h), WHITE)
        else:
            p.fillRect(QRectF(0, h - white_h, w, white_h), WHITE)
        p.setPen(QPen(MIDLINE, 1))
        p.drawLine(0, h // 2, w, h // 2)
        p.setPen(QPen(FRAME, 1))
        p.drawRect(0, 0, w - 1, h - 1)
        ev = st.evaluation
        if self.show_numbers and ev is not None:
            white_ahead = ev.white_share() >= 0.5
            # the number sits at the end of the bar belonging to the side that is ahead
            at_top = white_ahead == st.flipped
            label = ev.label() + ("" if st.turn_known else "*")
            self._text(p, w, h, label, top=at_top, color=BLACK if white_ahead else WHITE)
        p.end()

    @staticmethod
    def _text(p: QPainter, w: int, h: int, text: str, top: bool, color: QColor) -> None:
        font = QFont()
        font.setBold(True)
        # shrink the font until the label fits the bar's width
        size = max(6, int(w * 0.55))
        while size > 6:
            font.setPixelSize(size)
            if QFontMetrics(font).horizontalAdvance(text) <= w - 2:
                break
            size -= 1
        font.setPixelSize(size)
        p.setFont(font)
        th = size + 3
        tr = QRectF(0, 2 if top else h - th - 2, w, th)
        p.setPen(color)
        p.drawText(tr, Qt.AlignCenter, text)


def square_center(state: BarState, square: int) -> QPointF:
    """Screen position of a square's centre on the board described by ``state``."""
    cell = state.size / 8
    file, rank = chess.square_file(square), chess.square_rank(square)
    col, row = (7 - file, rank) if state.flipped else (file, 7 - rank)
    return QPointF(state.x + (col + 0.5) * cell, state.y + (row + 0.5) * cell)


def arrow_polygon(state: BarState, uci: str, width: float = 1.0) -> QPolygonF | None:
    """Outline of a lichess-style arrow for ``uci`` in screen coordinates."""
    try:
        move = chess.Move.from_uci(uci)
    except ValueError:
        return None
    if move.from_square == move.to_square:
        return None
    cell = state.size / 8
    a, b = square_center(state, move.from_square), square_center(state, move.to_square)
    dx, dy = b.x() - a.x(), b.y() - a.y()
    length = math.hypot(dx, dy)
    ux, uy = dx / length, dy / length          # along the arrow
    nx, ny = -uy, ux                           # across it
    shaft = cell * 0.16 / 2 * width
    head_w = cell * 0.42 / 2 * width
    head_l = min(cell * 0.45, length * 0.6)
    tip = QPointF(b.x() - ux * cell * 0.1, b.y() - uy * cell * 0.1)   # stop short of the centre
    neck = QPointF(tip.x() - ux * head_l, tip.y() - uy * head_l)

    def off(pt: QPointF, d: float) -> QPointF:
        return QPointF(pt.x() + nx * d, pt.y() + ny * d)

    return QPolygonF([off(a, shaft), off(neck, shaft), off(neck, head_w), tip,
                      off(neck, -head_w), off(neck, -shaft), off(a, -shaft)])


def ring_path(state: BarState, square: int, width: float = 0.07) -> QPainterPath:
    """A circle around a square, like the ones drawn on lichess."""
    cell = state.size / 8
    c = square_center(state, square)
    outer, inner = cell * 0.47, cell * (0.47 - width)
    path = QPainterPath()
    path.setFillRule(Qt.OddEvenFill)
    path.addEllipse(c, outer, outer)
    path.addEllipse(c, inner, inner)
    return path


class MarksWindow(QWidget):
    """Draws the best-move arrow and, in learn mode, threat arrows and rings over a board."""

    def __init__(self, colors: dict[str, QColor]):
        super().__init__(None)
        self.colors = colors
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                            | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus
                            | Qt.NoDropShadowWindowHint | Qt.X11BypassWindowManagerHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.shapes: list[tuple[QPainterPath, QColor]] = []   # in window coordinates
        self._key: tuple | None = None

    def showEvent(self, event):  # noqa: N802 - Qt naming
        super().showEvent(event)
        exclude_from_capture(self)

    def set_marks(self, state: BarState) -> bool:
        """Place the marks for ``state``; False if there is nothing to draw."""
        key = (state.x, state.y, state.size, state.flipped, state.best_move,
               state.threat_move, state.rings, state.second_move, state.hint,
               tuple(c.rgba() for c in self.colors.values()))
        if key == self._key:
            return bool(self.shapes)
        self._key = key
        shapes: list[tuple[QPainterPath, QColor]] = []
        for square, mine in state.rings:
            shapes.append((ring_path(state, square), self.colors["ring_mine" if mine else "ring_theirs"]))
        if state.hint is not None:
            shapes.append((ring_path(state, state.hint, 0.12), self.colors["best"]))
        # Drawn back to front: the best move ends up on top.
        for uci, color, width in ((state.threat_move, "threat", 0.8), (state.second_move, "second", 0.8),
                                  (state.best_move, "best", 1.0)):
            poly = arrow_polygon(state, uci, width) if uci else None
            if poly is not None:
                path = QPainterPath()
                path.addPolygon(poly)
                path.closeSubpath()
                shapes.append((path, self.colors[color]))
        if not shapes:
            self.shapes = []
            return False
        box = QRect(round(state.x), round(state.y), round(state.size), round(state.size))
        self.shapes = [(path.translated(-box.x(), -box.y()), color) for path, color in shapes]
        if box != self.geometry():
            self.setGeometry(box)
        if sys.platform.startswith("linux"):
            # Without a compositor a translucent window is drawn opaque: cut it to the marks.
            region = QRegion()
            for path, _ in self.shapes:
                for poly in path.toFillPolygons():
                    region = region.united(QRegion(poly.toPolygon()))
            self.setMask(region)
        self.update()
        return True

    def paintEvent(self, event):  # noqa: N802
        if not self.shapes:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        for path, color in self.shapes:
            p.setBrush(color)
            p.drawPath(path)
        p.end()


class CaptionWindow(QWidget):
    """A line of text just above a board (below it when the screen ends there).

    In the middle: sites put the player's name on the left and the clock on the right.
    """

    def __init__(self):
        super().__init__(None)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                            | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus
                            | Qt.NoDropShadowWindowHint | Qt.X11BypassWindowManagerHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.text = ""

    def showEvent(self, event):  # noqa: N802 - Qt naming
        super().showEvent(event)
        exclude_from_capture(self)

    def set_state(self, state: BarState, screen_top: float) -> None:
        font = QFont()
        font.setPixelSize(max(11, min(15, round(state.size / 40))))
        self.setFont(font)
        metrics = QFontMetrics(font)
        height = metrics.height() + 4
        self.text = metrics.elidedText(state.caption, Qt.ElideRight, int(state.size) - 12)
        y = state.y - height - 2
        if y < screen_top:
            y = state.y + state.size + 2
        width = metrics.horizontalAdvance(self.text) + 12
        geo = QRect(round(state.x + (state.size - width) / 2), round(y), width, height)
        if geo != self.geometry():
            self.setGeometry(geo)
        self.update()

    def paintEvent(self, event):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(38, 36, 33, 225))
        p.drawRoundedRect(self.rect(), 4, 4)
        p.setPen(QColor(230, 230, 230))
        p.drawText(self.rect(), Qt.AlignCenter, self.text)
        p.end()


class OverlayManager:
    """Creates, moves and removes the windows to match the boards on screen."""

    def __init__(self, bar_width: int = 0, show_numbers: bool = True, colors: dict[str, str] | None = None):
        self.bar_width = bar_width
        self.show_numbers = show_numbers
        self.colors = palette(colors or {})
        self.captions: dict[tuple, CaptionWindow] = {}
        self.windows: dict[tuple, BarWindow] = {}
        self.marks: dict[tuple, MarksWindow] = {}
        self.visible = True

    def set_style(self, bar_width: int, show_numbers: bool, colors: dict[str, str]) -> None:
        """Take over changed settings; the next update shows them."""
        self.bar_width, self.show_numbers = bar_width, show_numbers
        self.colors.update(palette(colors))      # shared with the windows
        for win in self.windows.values():
            win.bar_width, win.show_numbers = bar_width, show_numbers

    def update(self, states: dict[tuple, BarState], screen_corner_of) -> None:
        """``screen_corner_of(state)``: the (left, top) of the screen a board is on."""
        for key in list(self.windows):
            if key not in states:
                self.windows.pop(key).close()
        for key in list(self.marks):
            if key not in states or not states[key].has_marks():
                self.marks.pop(key).close()
        for key in list(self.captions):
            if key not in states or not states[key].caption:
                self.captions.pop(key).close()
        for key, state in states.items():
            win = self.windows.get(key)
            if win is None:
                win = BarWindow(self.bar_width, self.show_numbers, screen_corner_of(state)[0])
                self.windows[key] = win
            win.set_state(state)
            if self.visible and not win.isVisible():
                win.show()
            if state.has_marks():
                marks = self.marks.get(key)
                if marks is None:
                    marks = self.marks[key] = MarksWindow(self.colors)
                if not marks.set_marks(state):
                    self.marks.pop(key).close()
                elif self.visible and not marks.isVisible():
                    marks.show()
            if state.caption:
                caption = self.captions.get(key)
                if caption is None:
                    caption = self.captions[key] = CaptionWindow()
                caption.set_state(state, screen_corner_of(state)[1])
                if self.visible and not caption.isVisible():
                    caption.show()

    def bar_rect(self, key) -> QRect | None:
        win = self.windows.get(key)
        return win.geometry() if win is not None else None

    def set_visible(self, on: bool) -> None:
        self.visible = on
        if not on:
            self.close()

    def close(self) -> None:
        self.update({}, lambda s: (0, 0))
