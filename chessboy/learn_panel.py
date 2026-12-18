"""Learn mode panel: explains the best move next to the board and lets you step through
the engine's line on a small board of its own."""

from __future__ import annotations

import html
import sys
from pathlib import Path

from . import chesscore as chess
from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPolygonF
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLayout, QPushButton, QVBoxLayout, QWidget

from .openings import Opening
from .overlay import exclude_from_capture, palette
from .teacher import NAME, Explanation

PANEL_WIDTH = 290
LIGHT = QColor(240, 217, 181)
DARK = QColor(181, 136, 99)
GLYPHS = {"K": "♔", "Q": "♕", "R": "♖", "B": "♗", "N": "♘", "P": "♙",
          "k": "♚", "q": "♛", "r": "♜", "b": "♝", "n": "♞", "p": "♟"}


def pieces_dir() -> Path:
    """Piece artwork, next to the package in a checkout or unpacked by PyInstaller."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / "assets" / "pieces" / "cburnett"


class MiniBoard(QWidget):
    """A small board showing one position, with an arrow for the move about to be played."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.board = chess.Board()
        self.flipped = False
        self.next_move: chess.Move | None = None
        self.last_move: chess.Move | None = None
        self.arrow_color = palette({})["best"]
        self._renderers: dict[str, object] = {}
        self.setMinimumSize(200, 200)

    def set_position(self, board: chess.Board, flipped: bool, next_move: chess.Move | None,
                     last_move: chess.Move | None) -> None:
        self.board, self.flipped, self.next_move, self.last_move = board, flipped, next_move, last_move
        self.update()

    def _renderer(self, code: str):
        if code not in self._renderers:
            renderer = None
            try:
                from PySide6.QtSvg import QSvgRenderer
                path = pieces_dir() / f"{code}.svg"
                if path.exists():
                    renderer = QSvgRenderer(str(path))
                    if not renderer.isValid():
                        renderer = None
            except ImportError:
                renderer = None
            self._renderers[code] = renderer
        return self._renderers[code]

    def _rect(self, square: int, cell: float) -> QRectF:
        f, r = chess.square_file(square), chess.square_rank(square)
        col, row = (7 - f, r) if self.flipped else (f, 7 - r)
        return QRectF(col * cell, row * cell, cell, cell)

    def heightForWidth(self, w: int) -> int:  # noqa: N802 - Qt naming
        return w

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def paintEvent(self, event):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        self.paint(p, self._cell())
        p.end()

    def _cell(self) -> float:
        return min(self.width(), self.height()) / 8

    def paint(self, p: QPainter, cell: float) -> None:
        self._paint_squares(p, cell)
        for sq, piece in self.board.piece_map().items():
            self._paint_piece(p, piece, self._rect(sq, cell))
        if self.next_move is not None and self.next_move.from_square != self.next_move.to_square:
            a = self._rect(self.next_move.from_square, cell).center()
            b = self._rect(self.next_move.to_square, cell).center()
            p.setPen(Qt.NoPen)
            p.setBrush(self.arrow_color)
            p.drawPath(_arrow(a, b, cell))

    def _paint_squares(self, p: QPainter, cell: float) -> None:
        for sq in chess.SQUARES:
            light = (chess.square_file(sq) + chess.square_rank(sq)) % 2 == 1
            p.fillRect(self._rect(sq, cell), LIGHT if light else DARK)
        if self.last_move is not None:
            for sq in (self.last_move.from_square, self.last_move.to_square):
                p.fillRect(self._rect(sq, cell), QColor(155, 199, 0, 105))

    def _paint_piece(self, p: QPainter, piece: chess.Piece, rect: QRectF) -> None:
        renderer = self._renderer(("w" if piece.color else "b") + piece.symbol().upper())
        if renderer is not None:
            renderer.render(p, rect)
            return
        font = QFont()
        font.setPixelSize(int(rect.height() * 0.8))
        p.setFont(font)
        p.setPen(QColor(20, 20, 20))
        p.drawText(rect, Qt.AlignCenter, GLYPHS[piece.symbol()])


def _arrow(a: QPointF, b: QPointF, cell: float) -> QPainterPath:
    dx, dy = b.x() - a.x(), b.y() - a.y()
    length = max(1e-6, (dx * dx + dy * dy) ** 0.5)
    ux, uy, nx, ny = dx / length, dy / length, -dy / length, dx / length
    shaft, head_w, head_l = cell * 0.08, cell * 0.22, min(cell * 0.45, length * 0.6)
    tip = QPointF(b.x() - ux * cell * 0.1, b.y() - uy * cell * 0.1)
    neck = QPointF(tip.x() - ux * head_l, tip.y() - uy * head_l)

    def off(pt, d):
        return QPointF(pt.x() + nx * d, pt.y() + ny * d)

    path = QPainterPath()
    path.addPolygon(QPolygonF([off(a, shaft), off(neck, shaft), off(neck, head_w), tip,
                               off(neck, -head_w), off(neck, -shaft), off(a, -shaft)]))
    path.closeSubpath()
    return path


STYLE = """
QWidget#panel { background: #262421; border: 1px solid #444; border-radius: 8px; }
QLabel { color: #e6e6e6; font-size: 12px; }
QLabel#title { font-size: 11px; color: #9a9a9a; font-weight: bold; }
QLabel#move { font-size: 16px; font-weight: bold; color: #ffffff; }
QPushButton { background: #3a3835; color: #e6e6e6; border: none; border-radius: 4px;
              padding: 3px 8px; font-size: 13px; }
QPushButton:hover { background: #4d4a46; }
QPushButton:disabled { color: #666; }
QPushButton#close { background: transparent; font-size: 14px; padding: 0 4px; }
"""


class LearnPanel(QWidget):
    """Always-on-top panel beside the board. It takes clicks (to step through the line)
    but never takes the keyboard focus away from the page."""

    close_requested = Signal()

    def __init__(self):
        super().__init__(None)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                            | Qt.WindowDoesNotAcceptFocus | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setObjectName("panel")
        self.setStyleSheet(STYLE)
        self._content_key: tuple | None = None
        self._start = chess.Board()
        self._line: list[chess.Move] = []
        self._step = 0
        self._flipped = False
        self.drag_offset = QPoint(0, 0)   # where the user dragged the panel, relative to its spot
        self._press: QPoint | None = None

        inner = QWidget(self)
        inner.setObjectName("panel")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        # The window always takes exactly the size its content needs.
        outer.setSizeConstraint(QLayout.SetFixedSize)
        outer.addWidget(inner)
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(12, 8, 12, 10)
        lay.setSpacing(6)

        head = QHBoxLayout()
        self.title = QLabel("LEARN MODE")
        self.title.setObjectName("title")
        close = QPushButton("✕")
        close.setObjectName("close")
        close.setToolTip("Turn learn mode off")
        close.clicked.connect(self.close_requested.emit)
        head.addWidget(self.title)
        head.addStretch(1)
        head.addWidget(close)
        lay.addLayout(head)

        self.opening = QLabel()
        self.opening.setWordWrap(True)
        self.opening.setTextFormat(Qt.RichText)
        lay.addWidget(self.opening)
        self.move_label = QLabel()
        self.move_label.setObjectName("move")
        self.move_label.setWordWrap(True)
        lay.addWidget(self.move_label)
        self.second = QLabel()
        lay.addWidget(self.second)
        self.reasons = QLabel()
        self.reasons.setWordWrap(True)
        self.reasons.setTextFormat(Qt.RichText)
        lay.addWidget(self.reasons)
        self.threat = QLabel()
        self.threat.setWordWrap(True)
        lay.addWidget(self.threat)

        self.mini = MiniBoard()
        self.mini.setFixedSize(PANEL_WIDTH - 24, PANEL_WIDTH - 24)
        lay.addWidget(self.mini)

        nav = QHBoxLayout()
        self.first_btn = QPushButton("⏮")
        self.prev_btn = QPushButton("◀")
        self.next_btn = QPushButton("▶")
        self.last_btn = QPushButton("⏭")
        for btn, step in ((self.first_btn, lambda: 0), (self.prev_btn, lambda: self._step - 1),
                          (self.next_btn, lambda: self._step + 1), (self.last_btn, lambda: len(self._line))):
            btn.clicked.connect(lambda _c=False, s=step: self.go(s()))
            btn.setFocusPolicy(Qt.NoFocus)
            nav.addWidget(btn)
        self.step_label = QLabel()
        nav.addWidget(self.step_label, 1, Qt.AlignRight)
        lay.addLayout(nav)
        self.line_label = QLabel()
        self.line_label.setWordWrap(True)
        self.line_label.setTextFormat(Qt.RichText)
        lay.addWidget(self.line_label)
        self.legend = QLabel()
        self.legend.setWordWrap(True)
        self.legend.setTextFormat(Qt.RichText)
        self.legend.setStyleSheet("color: #8a8a8a; font-size: 10px;")
        lay.addWidget(self.legend)
        text_width = PANEL_WIDTH - 24
        for label in (self.opening, self.move_label, self.second, self.reasons, self.threat, self.line_label,
                      self.legend):
            label.setFixedWidth(text_width)   # wrapped text needs a known width to size itself
        self.set_colors(palette({}))

    def set_colors(self, colors: dict[str, QColor]) -> None:
        """Text and legend in the colours of the arrows, light enough for the dark panel."""
        def readable(name: str) -> str:
            h, s, _l, _a = colors[name].getHslF()
            return QColor.fromHslF(max(h, 0.0), min(s, 0.75), max(_l, 0.66)).name()

        self.second.setStyleSheet(f"color: {readable('second')};")
        self.threat.setStyleSheet(f"color: {readable('threat')};")
        self.legend.setText("".join(f'<span style="color: {readable(name)};">{mark}</span> {text}  ' for
                                    name, mark, text in (
            ("best", "➜", "best move"), ("second", "➜", "second best"),
            ("threat", "➜", "the opponent's threat or move"),
            ("ring_mine", "◯", "your piece can be won"), ("ring_theirs", "◯", "theirs can be won"))))
        self.mini.arrow_color = colors["best"]
        self.mini.update()

    def showEvent(self, event):  # noqa: N802 - Qt naming
        super().showEvent(event)
        exclude_from_capture(self)

    # -- content -----------------------------------------------------------
    def set_content(self, fen: str, flipped: bool, ex: Explanation | None, mine: bool,
                    eval_text: str, second_san: str | None = None, opening: Opening | None = None,
                    hint: str | None = None) -> None:
        """``hint``: how to get the next hint, when only the piece to move is to be told yet."""
        key = (fen, flipped, ex, mine, eval_text, second_san, opening, hint)
        if key == self._content_key:
            return
        old_fen = self._content_key[0] if self._content_key else None
        old_line = list(self._line)
        self._content_key = key
        self._start = chess.Board(fen)
        self._flipped = flipped
        side = "White" if self._start.turn == chess.WHITE else "Black"
        self.opening.setVisible(opening is not None)
        if opening is not None:
            self.opening.setText(f"<b>{html.escape(opening.name)}</b><br>"
                                 f'<span style="color: #9a9a9a;">{opening.eco} · '
                                 f"{html.escape(opening.status())}</span>")
        hidden = hint is not None and ex is not None
        if ex is None:
            self.move_label.setText("Thinking…")
            self.reasons.setText("")
            self.threat.setText("")
            self._line = []
        elif hidden:
            piece = self._start.piece_at(chess.parse_square(ex.move_uci[:2]))
            self.move_label.setText(f"Hint: move the {NAME[piece.piece_type]} on {ex.move_uci[:2]}")
            self.reasons.setText(html.escape(f"Where would you play it? {hint}"))
            self._line = []
        else:
            if mine:
                self.move_label.setText(f"Best move: {ex.move_san}  ({eval_text})")
            else:
                self.move_label.setText(f"{side} will likely play {ex.move_san}  ({eval_text})")
            self.reasons.setText("".join(f"• {html.escape(r)}<br>" for r in ex.reasons).removesuffix("<br>"))
            self._line = [chess.Move.from_uci(m.uci) for m in ex.line]
        if ex is not None:
            self.threat.setText(ex.threat_text or "")
            self.threat.setVisible(bool(ex.threat_text))
        self.second.setText(f"Second best: {second_san}" if second_san and not hidden else "")
        self.second.setVisible(bool(self.second.text()))
        # The search keeps refining the line: stay where the user stepped to as long as
        # the moves up to there are unchanged.
        if fen != old_fen or old_line[:self._step] != self._line[:self._step]:
            self._step = 0
        self.go(self._step)

    def go(self, step: int) -> None:
        self._step = max(0, min(step, len(self._line)))
        board = self._start.copy(stack=False)
        last = None
        for move in self._line[:self._step]:
            board.push(move)
            last = move
        nxt = self._line[self._step] if self._step < len(self._line) else None
        self.mini.set_position(board, self._flipped, nxt, last)
        self.first_btn.setEnabled(self._step > 0)
        self.prev_btn.setEnabled(self._step > 0)
        self.next_btn.setEnabled(self._step < len(self._line))
        self.last_btn.setEnabled(self._step < len(self._line))
        self.step_label.setText(f"{self._step}/{len(self._line)}" if self._line else "")
        ex = self._content_key[2] if self._content_key else None
        sans = [m.san for m in ex.line] if ex is not None and self._line else []
        parts = []
        for i, san in enumerate(sans):
            text = html.escape(san)
            parts.append(f"<b><u>{text}</u></b>" if i == self._step else text)
        self.line_label.setText(("Line: " + " ".join(parts)) if parts else "")

    # -- dragging ------------------------------------------------------------
    def mousePressEvent(self, event):  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._press = event.globalPosition().toPoint() - self.pos()

    def mouseMoveEvent(self, event):  # noqa: N802
        if self._press is not None:
            new = event.globalPosition().toPoint() - self._press
            self.drag_offset += new - self.pos()
            self.move(new)

    def mouseReleaseEvent(self, event):  # noqa: N802
        self._press = None
